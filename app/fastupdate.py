"""Fast-update module: event log, pre-warm record, keep-alive check, delta summary.

Pure and defensive by design: every public function catches its own errors and
returns a safe default instead of raising, and nothing here makes a network
call. Persistence goes through ``app.storage`` (local JSON file, mirrored to
Postgres when configured), exactly like the rest of the app.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

from app import storage

MAX_EVENTS = 500
EVENTS_FILE = "autolearn_events.json"
WARMUP_FILE = "autolearn_warmup.json"
KEEPALIVE_INTERVAL_SECONDS = 240

# Kinds of fast-update events. Anything else is still recorded as given, but
# only these kinds are counted by summarise_delta().
EVENT_KINDS = frozenset({
    "score", "odds_move", "lineup", "injury", "red_card", "goal", "reprice", "health",
})

# Delta-summary buckets: which event kinds count towards each total.
_SCORE_KINDS = {"score", "goal"}
_ODDS_KINDS = {"odds_move", "reprice"}
_LINEUP_KINDS = {"lineup", "injury"}

_KEEPALIVE_GUIDANCE = (
    "Render's free tier sleeps after a period with no traffic, so the app needs "
    "a ping to /healthz at least every 240 seconds, or an always-on instance, "
    "to stay awake. The app also pings itself every 60 seconds while it is "
    "running, but a self-ping cannot wake the app once Render's free tier has "
    "spun it down — when the service is asleep its own code is not running, "
    "so nothing inside it can ping. The outside 1-minute ping is what wakes "
    "it and keeps it from spinning down in the first place; self-ping is the "
    "in-app backup. This check makes no network calls and buys no paid service."
)

_lock = threading.Lock()
_events_cache: list[dict] | None = None
_warmup_cache: dict | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(value) -> datetime | None:
    """Parse an ISO timestamp, or None when it is missing/unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _load_events() -> list[dict]:
    global _events_cache
    if _events_cache is not None:
        return _events_cache
    try:
        stored = storage.read(EVENTS_FILE, [])
        events = [e for e in stored if isinstance(e, dict)] if isinstance(stored, list) else []
    except Exception:  # noqa: BLE001 - never raise
        events = []
    _events_cache = events[-MAX_EVENTS:]
    return _events_cache


def _save_events(events: list[dict]) -> None:
    try:
        storage.write(EVENTS_FILE, events[-MAX_EVENTS:])
    except Exception:  # noqa: BLE001 - never raise
        pass


def _load_warmup() -> dict:
    global _warmup_cache
    if _warmup_cache is not None:
        return _warmup_cache
    try:
        stored = storage.read(WARMUP_FILE, {})
        _warmup_cache = stored if isinstance(stored, dict) else {}
    except Exception:  # noqa: BLE001 - never raise
        _warmup_cache = {}
    return _warmup_cache


def _reset() -> None:
    """Clear the in-memory caches (used by tests; next read reloads from storage)."""
    global _events_cache, _warmup_cache
    with _lock:
        _events_cache = None
        _warmup_cache = None


def record_event(kind, fixture_id=None, data=None) -> dict:
    """Append one fast-update event, keeping only the last 500.

    Returns the event dict: {"seq", "ts", "kind", "fixture_id", "data"}.
    Never raises; on any failure returns a best-effort event that was not stored.
    """
    try:
        event_kind = str(kind) if kind is not None else "health"
        event_data = data if isinstance(data, dict) else {}
        event_fixture = str(fixture_id) if fixture_id is not None else None
        global _events_cache
        with _lock:
            events = _load_events()
            seq = (events[-1].get("seq", 0) if events else 0) or 0
            try:
                seq = int(seq)
            except (TypeError, ValueError):
                seq = 0
            event = {
                "seq": seq + 1,
                "ts": _now_iso(),
                "kind": event_kind,
                "fixture_id": event_fixture,
                "data": event_data,
            }
            events.append(event)
            trimmed = events[-MAX_EVENTS:]
            _events_cache = trimmed
            _save_events(trimmed)
        return event
    except Exception:  # noqa: BLE001 - never raise
        return {
            "seq": 0,
            "ts": _now_iso(),
            "kind": str(kind) if kind is not None else "health",
            "fixture_id": str(fixture_id) if fixture_id is not None else None,
            "data": data if isinstance(data, dict) else {},
        }


def events_since(seq) -> dict:
    """Events recorded after ``seq``: {"events": [...], "latest_seq": int}."""
    try:
        try:
            after = int(seq)
        except (TypeError, ValueError):
            after = 0
        events = _load_events()
        latest = 0
        try:
            latest = int(events[-1].get("seq", 0)) if events else 0
        except (TypeError, ValueError):
            latest = 0
        return {"events": [e for e in events if _seq_of(e) > after], "latest_seq": latest}
    except Exception:  # noqa: BLE001 - never raise
        return {"events": [], "latest_seq": 0}


def _seq_of(event: dict) -> int:
    try:
        return int(event.get("seq", 0))
    except (TypeError, ValueError):
        return 0


def warmup_seconds(start, end) -> float | None:
    """Seconds between two ISO timestamps, or None when either is unusable."""
    try:
        started = _parse_iso(start)
        finished = _parse_iso(end)
        if started is None or finished is None:
            return None
        return (finished - started).total_seconds()
    except Exception:  # noqa: BLE001 - never raise
        return None


def record_warmup(started_at, finished_at, sports_loaded=0, fixtures=0, history_rows=0) -> dict:
    """Record a pre-warm run and persist it. Returns the stored record."""
    try:
        record = {
            "started_at": started_at,
            "finished_at": finished_at,
            "seconds": warmup_seconds(started_at, finished_at),
            "sports_loaded": int(sports_loaded or 0),
            "fixtures": int(fixtures or 0),
            "history_rows": int(history_rows or 0),
        }
    except Exception:  # noqa: BLE001 - never raise
        record = {
            "started_at": started_at,
            "finished_at": finished_at,
            "seconds": None,
            "sports_loaded": 0,
            "fixtures": 0,
            "history_rows": 0,
        }
    try:
        global _warmup_cache
        _warmup_cache = record
        storage.write(WARMUP_FILE, record)
    except Exception:  # noqa: BLE001 - never raise
        pass
    return record


def warmup_status() -> dict:
    """{"warmed", "seconds", "sports_loaded", "fixtures", "history_rows", "last_warmup"}."""
    try:
        record = _load_warmup()
        finished = record.get("finished_at")
        seconds = record.get("seconds")
        if seconds is None and record.get("started_at") and finished:
            seconds = warmup_seconds(record.get("started_at"), finished)
        return {
            "warmed": bool(finished),
            "seconds": float(seconds) if isinstance(seconds, (int, float)) else None,
            "sports_loaded": int(record.get("sports_loaded") or 0),
            "fixtures": int(record.get("fixtures") or 0),
            "history_rows": int(record.get("history_rows") or 0),
            "last_warmup": finished if isinstance(finished, str) else None,
        }
    except Exception:  # noqa: BLE001 - never raise
        return {
            "warmed": False,
            "seconds": None,
            "sports_loaded": 0,
            "fixtures": 0,
            "history_rows": 0,
            "last_warmup": None,
        }


def keepalive_status(last_ping_iso, interval_seconds=KEEPALIVE_INTERVAL_SECONDS) -> dict:
    """{"alive", "next_ping_in_seconds", "guidance"} for the Render free tier.

    ``alive`` is True when a ping arrived within the last ``interval_seconds``.
    Makes no network calls and buys nothing; the guidance says so in plain English.
    """
    try:
        interval = float(interval_seconds) if interval_seconds else float(KEEPALIVE_INTERVAL_SECONDS)
    except (TypeError, ValueError):
        interval = float(KEEPALIVE_INTERVAL_SECONDS)
    try:
        last_ping = _parse_iso(last_ping_iso)
        if last_ping is None:
            return {"alive": False, "next_ping_in_seconds": 0.0, "guidance": _KEEPALIVE_GUIDANCE}
        elapsed = (datetime.now(timezone.utc) - last_ping).total_seconds()
        alive = elapsed < interval
        return {
            "alive": alive,
            "next_ping_in_seconds": max(0.0, interval - elapsed) if alive else 0.0,
            "guidance": _KEEPALIVE_GUIDANCE,
        }
    except Exception:  # noqa: BLE001 - never raise
        return {"alive": False, "next_ping_in_seconds": 0.0, "guidance": _KEEPALIVE_GUIDANCE}


def summarise_delta(events) -> dict:
    """Count what changed in a list of events.

    scores_changed counts "score" + "goal", odds_changed counts "odds_move" +
    "reprice", lineups_changed counts "lineup" + "injury"; fixtures is the
    sorted list of fixture ids the events belong to.
    """
    try:
        rows = list(events) if events is not None else []
    except Exception:  # noqa: BLE001 - never raise
        rows = []
    scores = odds = lineups = 0
    fixtures: set[str] = set()
    for event in rows:
        if not isinstance(event, dict):
            continue
        kind = event.get("kind")
        if kind in _SCORE_KINDS:
            scores += 1
        if kind in _ODDS_KINDS:
            odds += 1
        if kind in _LINEUP_KINDS:
            lineups += 1
        fixture_id = event.get("fixture_id")
        if fixture_id is not None:
            fixtures.add(str(fixture_id))
    return {
        "scores_changed": scores,
        "odds_changed": odds,
        "lineups_changed": lineups,
        "fixtures": sorted(fixtures),
    }


def filter_guard_present() -> bool:
    """True when app.js carries the preserveCompetition() filter-reset guard."""
    try:
        app_js = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js"
        text = app_js.read_text(encoding="utf-8")
        return "preserveCompetition()" in text and "restoreCompetition()" in text
    except Exception:  # noqa: BLE001 - never raise
        return False


def status() -> dict:
    """{"prewarmed", "latest_seq", "events", "keepalive", "filter_guard"}."""
    try:
        warmup = warmup_status()
        events = _load_events()
        latest_seq = 0
        last_ping = None
        try:
            latest_seq = int(events[-1].get("seq", 0)) if events else 0
        except (TypeError, ValueError):
            latest_seq = 0
        for event in reversed(events):
            if isinstance(event, dict) and event.get("kind") == "health":
                last_ping = event.get("ts")
                break
        return {
            "prewarmed": bool(warmup.get("warmed")),
            "latest_seq": latest_seq,
            "events": len(events),
            "keepalive": keepalive_status(last_ping),
            "filter_guard": filter_guard_present(),
        }
    except Exception:  # noqa: BLE001 - never raise
        return {
            "prewarmed": False,
            "latest_seq": 0,
            "events": 0,
            "keepalive": keepalive_status(None),
            "filter_guard": False,
        }
