"""Auto bug-fix + auto-update + emergency manual controls for RDK BETS.

Automatic by default, manual emergency override when Ricardo needs it.

What this module does
---------------------
1. Health monitor: checks every sport's availability, fixture count and
   error, plus whether the app has finished loading, and logs every check
   (capped) to ``selfheal_health_log.json`` via ``app.storage`` (Postgres
   mirror when DATABASE_URL is set), so the log survives deploys. The same
   loop records a self-ping every 60 seconds (``record_self_ping``): while
   the app is running it calls its own /healthz, so the instance stays
   warm between outside pings. A self-ping cannot wake the app once
   Render's free tier has spun it down — that is the outside 1-minute
   ping's job, and the /api/keepalive guidance says so in plain English.
2. Auto bug detection + safe auto-remedies only. The remedies are a fixed
   whitelist — they NEVER delete data, NEVER change a locked prediction,
   NEVER change an env var, NEVER spend money and NEVER push code:
   - stale snapshot: a sport served from the previous run's snapshot with
     the old fatal error (e.g. "football-data.co.uk did not return enough
     results") is neutralised serve-time to the updating message. This
     reuses the rule already in ``app.main._neutralise_stale_sports``;
     it is not duplicated here, only detected and labelled.
   - cold start not loaded: wait and re-check, never crash.
   - a sport failing to load: retry once with fail-fast, then mark it
     degraded and load fixtures from the other source, never raise the
     old fatal error.
   - 429 rate-limit: back off, use cached data, retry next cycle.
   - empty fixtures: retry ESPN once, then the honest "updating" message,
     never a fatal error.
3. Auto-update pipeline (safe only): check GitHub main for a new commit
   (read-only), record the diff summary, and ONLY if the test suite passes
   record the commit as "ready to deploy". It NEVER auto-deploys to Render
   on its own — a deploy needs Ricardo's go-ahead or the manual emergency
   redeploy button. That rule is also written in RDK_IMPROVEMENTS.md §13.
4. Emergency manual controls (routes in ``app.main``, behind the existing
   access-hash gate, every action logged): pause / resume auto mode,
   rollback to the last known-good snapshot, redeploy (returns the exact
   Render manual-deploy steps — it does NOT call Render's API).

State lives in ``selfheal_state.json`` and ``selfheal_health_log.json``
via ``app.storage``. Colours are not touched anywhere in this module.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app import storage

STATE_FILE = "selfheal_state.json"
HEALTH_LOG_FILE = "selfheal_health_log.json"
MAX_HEALTH_LOG = 500
MAX_ACTIONS = 200

# Self-ping: while the app is running, its own tick calls its own /healthz
# every 60 seconds so the instance stays warm between outside pings.
# Honest limit (also in the /api/keepalive guidance): a self-ping can only
# run while the app is running. Once Render's free tier has spun the
# service down, its own code is not running, so nothing inside it can ping
# it awake. The outside 1-minute ping is what wakes it / keeps it from
# spinning down in the first place; self-ping is the in-app backup.
SELF_PING_CADENCE_SECONDS = 60
SELF_PING_NOTE = (
    "Self-ping keeps the app warm while it is running, but it cannot wake "
    "the app from Render's free-tier sleep — when the service is spun down, "
    "its own code is not running, so nothing inside it can ping. The "
    "outside 1-minute ping is what wakes it and keeps it from spinning "
    "down in the first place; self-ping is the in-app backup."
)

# Must stay identical to app.main.STALE_SPORT_MESSAGE (main.py imports this
# module, so the text lives here too rather than creating a circular import).
UPDATING_MESSAGE = (
    "Updating data — the first load after this deploy is still running. "
    "Fixtures will appear when it finishes."
)

# The only auto-remedies this module is ever allowed to apply. Anything not
# on this list is reported as a problem for a human, never fixed silently.
ALLOWED_REMEDIES = (
    "neutralise_stale_error",
    "wait_cold_start",
    "retry_once_fail_fast",
    "mark_degraded_use_other_source",
    "backoff_use_cache",
    "retry_espn_once",
    "show_updating_message",
)

FORBIDDEN = (
    "delete data", "change a locked prediction", "change an env var",
    "spend money", "push code", "auto-deploy",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _state() -> dict:
    return _read(STATE_FILE, {
        "auto_paused": False, "last_health_check": None, "last_auto_fix": None,
        "last_update_check": None, "actions": [], "rollbacks": 0,
    })


def _save_state(state: dict) -> None:
    _write(STATE_FILE, state)


def _log_action(state: dict, action: str, detail: str) -> dict:
    entry = {"at": _now(), "action": action, "detail": detail}
    actions = state.setdefault("actions", [])
    actions.append(entry)
    state["actions"] = actions[-MAX_ACTIONS:]
    return entry


def should_self_ping(last_at_iso: str | None, now_iso: str | None = None,
                   cadence_seconds: int = SELF_PING_CADENCE_SECONDS) -> bool:
    """True when a self-ping is due: never pinged, or at least ``cadence``
    seconds since the last one. Never raises; a bad timestamp means due."""
    from datetime import datetime as _dt

    try:
        cadence = float(cadence_seconds) if cadence_seconds else float(SELF_PING_CADENCE_SECONDS)
    except (TypeError, ValueError):
        cadence = float(SELF_PING_CADENCE_SECONDS)
    if not last_at_iso:
        return True
    try:
        last = _dt.fromisoformat(str(last_at_iso).replace("Z", "+00:00"))
        now = _dt.fromisoformat(str(now_iso).replace("Z", "+00:00")) if now_iso else _dt.now(timezone.utc)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return (now - last).total_seconds() >= cadence
    except (TypeError, ValueError):
        return True


def record_self_ping(status: str, detail: str = "") -> dict:
    """Record one self-ping result: last ping in state (shown in
    /api/status) plus one compact line in the self-heal health log
    (capped at 500 entries). Never raises — a failed record must never
    break the tick that called it."""
    try:
        entry = {"at": _now(), "kind": "self_ping",
                 "status": str(status or "unknown"),
                 "detail": str(detail or "")[:200]}
        state = _state()
        state["last_self_ping"] = entry
        _save_state(state)
        log = _read(HEALTH_LOG_FILE, [])
        log.append(entry)
        _write(HEALTH_LOG_FILE, log[-MAX_HEALTH_LOG:])
        return entry
    except Exception:  # noqa: BLE001 - recording must never break the tick
        return {"at": _now(), "kind": "self_ping", "status": str(status or "unknown"),
                "detail": str(detail or "")[:200]}


# ------------------------------------------------------------------ detection

def check_sport(info: dict, loaded: bool) -> dict:
    """Check one sport's describe() row and name the problem + safe remedy.

    ``info`` is a sport describe dict (id, available, fixtures count or
    list, error, data_through). Returns status ok/degraded/down, a list of
    issues, the remedy to apply, and the message the user should see.
    Nothing here touches data — it only classifies.
    """
    sport_id = str(info.get("id") or info.get("sport") or "unknown")
    available = bool(info.get("available"))
    error = str(info.get("error") or "")
    fixtures = info.get("fixtures")
    n_fixtures = len(fixtures) if isinstance(fixtures, (list, tuple)) else (
        int(fixtures) if isinstance(fixtures, int) else None)
    issues: list[str] = []
    remedy = None
    message = None

    if not loaded:
        issues.append("app still loading (cold start)")
        remedy = "wait_cold_start"
        message = UPDATING_MESSAGE
        return {"sport": sport_id, "status": "down", "issues": issues,
                "remedy": remedy, "message": message, "available": False}

    if not available and "did not return enough results" in error:
        issues.append(f"stale snapshot error: {error[:120]}")
        remedy = "neutralise_stale_error"
        message = UPDATING_MESSAGE
        return {"sport": sport_id, "status": "degraded", "issues": issues,
                "remedy": remedy, "message": message, "available": False}

    if not available:
        issues.append(f"sport unavailable: {error[:120] or 'no error given'}")
        remedy = "retry_once_fail_fast"
        message = UPDATING_MESSAGE
        return {"sport": sport_id, "status": "down", "issues": issues,
                "remedy": remedy, "message": message, "available": False}

    if "429" in error or "rate limit" in error.lower():
        issues.append("rate-limited (429) by a data source")
        remedy = "backoff_use_cache"
        message = "Updating data — a data source is rate-limiting us, using cached data for now."
        return {"sport": sport_id, "status": "degraded", "issues": issues,
                "remedy": remedy, "message": message, "available": True}

    if n_fixtures == 0:
        issues.append("sport available but no fixtures listed")
        remedy = "retry_espn_once"
        message = UPDATING_MESSAGE
        return {"sport": sport_id, "status": "degraded", "issues": issues,
                "remedy": remedy, "message": message, "available": True}

    return {"sport": sport_id, "status": "ok", "issues": [],
            "remedy": None, "message": None, "available": True}


def health_check(sports: dict, loaded: bool, error_rates: dict | None = None) -> dict:
    """Run one health check over all sports and apply safe auto-remedies.

    ``sports`` maps sport id -> describe dict. Auto-remedies are applied
    (as records — this module never deletes or rewrites live data) unless
    auto mode is paused, in which case problems are reported only.
    Every check is logged to the health log (capped at 500 entries).
    """
    state = _state()
    paused = bool(state.get("auto_paused"))
    per_sport = {}
    fixes: list[dict] = []
    for sport_id, info in (sports or {}).items():
        row = dict(info or {})
        row.setdefault("id", sport_id)
        checked = check_sport(row, loaded)
        per_sport[sport_id] = checked
        if checked["remedy"] and checked["remedy"] in ALLOWED_REMEDIES:
            fix = {"sport": sport_id, "pattern": checked["issues"][0] if checked["issues"] else "unknown",
                   "remedy": checked["remedy"], "message": checked["message"],
                   "applied": not paused,
                   "why": "Safe auto-remedy only — no data deleted, no locked prediction changed."}
            fixes.append(fix)
            if not paused:
                state["last_auto_fix"] = {"at": _now(), **fix}
    statuses = [r["status"] for r in per_sport.values()]
    overall = "ok"
    if "down" in statuses:
        overall = "down"
    elif "degraded" in statuses:
        overall = "degraded"
    if not loaded:
        overall = "down"
    result = {"at": _now(), "loaded": bool(loaded), "overall": overall,
              "auto_paused": paused, "sports": per_sport, "auto_fixes": fixes,
              "error_rates": error_rates or {}}
    state["last_health_check"] = result
    _save_state(state)
    log = _read(HEALTH_LOG_FILE, [])
    log.append(result)
    _write(HEALTH_LOG_FILE, log[-MAX_HEALTH_LOG:])
    return result


def health_log(limit: int = 50) -> list[dict]:
    """Most recent health checks, newest first."""
    log = _read(HEALTH_LOG_FILE, [])
    return list(reversed(log[-int(limit):]))


# ------------------------------------------------------------------ auto-update

def update_check(current_sha: str, latest_sha: str, changed_files: list,
                 test_count: int = 0, tests_passed: int = 0, tests_failed: int = 0) -> dict:
    """Record one auto-update check. Never deploys anything.

    A commit is "ready to deploy" only when a newer commit exists AND the
    test suite passed with zero failures. Otherwise it is "not ready" with
    the reason. ``auto_deploy`` is always False: a deploy needs Ricardo's
    go-ahead or the manual emergency redeploy button.
    """
    state = _state()
    current = str(current_sha or "").strip()
    latest = str(latest_sha or "").strip()
    if not latest or latest == current:
        result = {"at": _now(), "current_sha": current, "latest_sha": latest,
                  "status": "up_to_date", "ready_to_deploy": False,
                  "auto_deploy": False, "changed_files": [],
                  "reason": "Already on the latest commit."}
    elif tests_failed:
        result = {"at": _now(), "current_sha": current, "latest_sha": latest,
                  "status": "not_ready", "ready_to_deploy": False,
                  "auto_deploy": False, "changed_files": list(changed_files or []),
                  "test_count": test_count, "tests_passed": tests_passed,
                  "tests_failed": tests_failed,
                  "reason": f"Tests failed ({tests_failed} failures) — not deploying."}
    elif test_count and tests_passed == test_count:
        result = {"at": _now(), "current_sha": current, "latest_sha": latest,
                  "status": "ready_to_deploy", "ready_to_deploy": True,
                  "auto_deploy": False, "changed_files": list(changed_files or []),
                  "test_count": test_count, "tests_passed": tests_passed,
                  "tests_failed": 0,
                  "reason": f"New commit {latest[:7]} passed {test_count} tests. "
                            "Ready to deploy — deploy needs Ricardo's go-ahead "
                            "or the emergency redeploy button. It will NOT deploy by itself."}
    else:
        result = {"at": _now(), "current_sha": current, "latest_sha": latest,
                  "status": "awaiting_tests", "ready_to_deploy": False,
                  "auto_deploy": False, "changed_files": list(changed_files or []),
                  "test_count": test_count, "tests_passed": tests_passed,
                  "tests_failed": tests_failed,
                  "reason": "New commit found, tests not yet run — not deploying."}
    state["last_update_check"] = result
    _save_state(state)
    return result


# ------------------------------------------------------------------ emergency

def pause() -> dict:
    """Pause auto-updates and auto-fixes. Manual controls still work."""
    state = _state()
    state["auto_paused"] = True
    entry = _log_action(state, "pause", "Auto-updates and auto-fixes paused. Manual emergency controls still work.")
    _save_state(state)
    return {"auto_paused": True, "action": entry}


def resume() -> dict:
    """Resume auto-updates and auto-fixes."""
    state = _state()
    state["auto_paused"] = False
    entry = _log_action(state, "resume", "Auto-updates and auto-fixes resumed.")
    _save_state(state)
    return {"auto_paused": False, "action": entry}


def rollback(saved_snapshot: dict) -> dict:
    """Restore the last known-good snapshot. Never deletes anything.

    ``saved_snapshot`` is the stored snapshot file (key -> [timestamp, body]).
    Entries are put back into the live snapshot cache; the stored copy is
    never changed. Returns an error dict when there is nothing to restore.
    """
    state = _state()
    if not saved_snapshot:
        return {"restored": False, "entries": 0,
                "error": "No known-good snapshot to restore — nothing was changed."}
    from app import snapshot as _snapshot

    count = 0
    for key, value in saved_snapshot.items():
        body = value[1] if isinstance(value, (list, tuple)) and len(value) == 2 else value
        try:
            _snapshot.put(str(key), body)
            count += 1
        except Exception:  # noqa: BLE001 - one bad entry must not stop the rest
            continue
    state["rollbacks"] = int(state.get("rollbacks") or 0) + 1
    entry = _log_action(state, "rollback",
                        f"Restored the last known-good snapshot ({count} entries). "
                        "Locked predictions were not touched.")
    _save_state(state)
    return {"restored": True, "entries": count, "rollbacks": state["rollbacks"],
            "label": "last known-good snapshot", "action": entry}


REDEPLOY_STEPS = [
    "1. Open the Render dashboard at https://dashboard.render.com and sign in (Google, as before).",
    "2. Open the rdk-bets service, then the Deploys page.",
    "3. Press Manual Deploy, then choose 'Deploy latest commit' — never 'Deploy a specific commit', so Auto-Deploy stays on.",
    "4. Wait for 'Deploy succeeded | Live', then wait several minutes for the first load — check /healthz until it says loaded: true.",
    "5. Open https://rdk-bets.onrender.com and check the Football tab lists fixtures.",
]


def redeploy() -> dict:
    """Mark ready-to-deploy and return the exact manual-deploy steps.

    This does NOT call Render's API and does NOT deploy anything itself.
    A deploy always happens by hand on the Render dashboard.
    """
    state = _state()
    entry = _log_action(state, "redeploy",
                        "Emergency redeploy requested. No deploy was triggered by the app — "
                        "follow the manual Render steps below.")
    _save_state(state)
    return {"deployed_by_app": False, "action": entry, "steps": list(REDEPLOY_STEPS),
            "note": "The app never deploys itself. Use the steps above on the Render dashboard."}


def emergency_status() -> dict:
    """One status view: auto mode, last checks, last fixes, last actions."""
    state = _state()
    actions = state.get("actions") or []
    return {"auto_paused": bool(state.get("auto_paused")),
            "auto_mode": "paused — manual only" if state.get("auto_paused") else "automatic",
            "last_health_check": state.get("last_health_check"),
            "last_auto_fix": state.get("last_auto_fix"),
            "last_update_check": state.get("last_update_check"),
            "last_emergency_action": actions[-1] if actions else None,
            "actions_logged": len(actions), "rollbacks": int(state.get("rollbacks") or 0)}


def emergency_page() -> dict:
    """Plain-English data for the Emergency page: what's working, what's
    broken, what the auto-fix did, and the big red manual buttons."""
    state = _state()
    last = state.get("last_health_check") or {}
    sports = last.get("sports") or {}
    working = [s for s, r in sports.items() if r.get("status") == "ok"]
    broken = [{"sport": s, "status": r.get("status"), "issues": r.get("issues") or [],
               "what_auto_fix_did": (r.get("remedy") or "none") if not state.get("auto_paused")
               else "auto-fix paused — nothing was done automatically"}
              for s, r in sports.items() if r.get("status") != "ok"]
    return {
        "title": "Emergency — RDK BETS",
        "auto_mode": "paused — manual only" if state.get("auto_paused") else "automatic",
        "plain_english": (
            "The app fixes small bugs by itself every minute. If something big "
            "breaks, use the buttons below. Nothing here deletes data or changes "
            "a locked prediction."),
        "working": working,
        "broken": broken,
        "last_health_check_at": last.get("at"),
        "last_auto_fix": state.get("last_auto_fix"),
        "last_update_check": state.get("last_update_check"),
        "buttons": [
            {"id": "pause", "label": "Pause auto-fix",
             "what_it_does": "Stops the app fixing things by itself. Manual buttons still work. Use this if the auto-fix keeps doing something you do not like."},
            {"id": "resume", "label": "Resume auto-fix",
             "what_it_does": "Lets the app fix small bugs by itself again, every minute."},
            {"id": "rollback", "label": "Rollback to last good version",
             "what_it_does": "Puts back the last known-good saved data. It does not delete anything and it does not change any locked prediction. Use this if the app shows wrong or broken data after an update."},
            {"id": "redeploy", "label": "Redeploy (manual steps)",
             "what_it_does": "Shows the exact steps to deploy the latest code on Render by hand. The app never deploys itself."},
        ],
    }


def health_summary(loaded: bool, sports: dict) -> dict:
    """Public-ish summary for GET /api/selfheal/health: ok/loaded, sports
    available, last fix. No internal state, no keys, no personal data."""
    available = sum(1 for r in (sports or {}).values() if r.get("available"))
    state = _state()
    return {"ok": bool(loaded) and available > 0, "loaded": bool(loaded),
            "sports_available": available, "sports_total": len(sports or {}),
            "last_auto_fix": state.get("last_auto_fix"),
            "last_health_check_at": (state.get("last_health_check") or {}).get("at")}


def status() -> dict:
    """Compact block for /api/status."""
    state = _state()
    last_ping = state.get("last_self_ping") or {}
    return {"auto_paused": bool(state.get("auto_paused")),
            "last_health_check_at": (state.get("last_health_check") or {}).get("at"),
            "last_auto_fix": state.get("last_auto_fix"),
            "last_update_check": state.get("last_update_check"),
            "last_self_ping_at": last_ping.get("at"),
            "last_self_ping": last_ping or None,
            "self_ping_cadence_seconds": SELF_PING_CADENCE_SECONDS,
            "self_ping_note": SELF_PING_NOTE,
            "rollbacks": int(state.get("rollbacks") or 0)}
