"""NAVIGATION / APP layer for RDK BETS — backend data endpoints.

Small, targeted helpers the existing frontend (``app/static/js/app.js``)
can call once the parent wires the routes in ``app/main.py``. No page is
recoloured and no theme is added here: per Ricardo, the app's colours stay
exactly as they are. Layout / navigation data only.

Persistence (filters, pins, last position) reuses ``app.storage`` — the
same JSON-on-disk / Postgres-mirror pattern as the rest of the app.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from datetime import datetime, timezone

from app import storage

UTC = timezone.utc

FILTERS_FILE = "nav_filters.json"
PINNED_FILE = "pinned_teams.json"
POSITION_FILE = "nav_position.json"
BACKUP_STATUS_FILE = "backup_status.json"

# NOTE (Ricardo, 9 Dec 2026): the app's colours stay the same. There is
# deliberately NO theme() / palette function and NO theme picker in this
# module — navigation and layout data only.

# ---------------------------------------------------------------- storage
def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _day_of(value) -> str | None:
    if not value:
        return None
    text = str(value)
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def _initials(name: str) -> str:
    """Same shape as the frontend's initials(): skip fc/afc/the/and; one
    word -> first 3 letters; otherwise first + last initial."""
    skip = {"fc", "afc", "the", "and"}
    parts = [p for p in re.split(r"\s+", str(name or "").replace("&", " "))
             if p and p.lower() not in skip]
    if not parts:
        return "—"
    if len(parts) == 1:
        return parts[0][:3].upper()
    return (parts[0][0] + parts[-1][0]).upper()


# ---------------------------------------------------------------- 15. thin game card
def game_card(fixture: dict) -> dict:
    """One thin game card in the existing frontend's shape: badge/initials,
    pick, confidence, predicted score and market chips. A chip is only
    included where its number exists — nothing is guessed."""
    f = fixture or {}
    probs = f.get("probs") or {}
    chips = {}
    for key, src in (("btts_pct", "btts_pct"), ("over25_pct", "over25_pct"),
                     ("under25_pct", "under25_pct")):
        if f.get(src) is not None:
            chips[key] = f[src]
    for key in ("home", "draw", "away"):
        if probs.get(key) is not None:
            chips[f"{key}_pct"] = probs[key]
    score = None
    if f.get("score_home") is not None and f.get("score_away") is not None:
        score = f"{f['score_home']}-{f['score_away']}"
    return {
        "shape": "thin-card",
        "id": f.get("id") or f.get("fixture_id"),
        "sport": f.get("sport"),
        "league": f.get("league") or f.get("competition_name"),
        "kickoff": f.get("start_time"),
        "time_label": f.get("time_label"),
        "status": f.get("status") or "scheduled",
        "live": str(f.get("status") or "").lower() in ("in", "live"),
        "home": f.get("home"), "away": f.get("away"),
        "home_initials": _initials(f.get("home") or ""),
        "away_initials": _initials(f.get("away") or ""),
        "badge": f.get("badge"),
        "score": score,
        "pick": f.get("pick"), "confidence": f.get("confidence"),
        "predicted_score": f.get("predicted_score"),
        "chips": chips,
    }


# ---------------------------------------------------------------- 16. pinned favourites
def pinned_teams() -> list[str]:
    return list(_read(PINNED_FILE, []))


def pin_team(team: str) -> list[str]:
    pins = _read(PINNED_FILE, [])
    name = str(team or "").strip()
    if name and name.lower() not in [str(t).lower() for t in pins]:
        pins.append(name)
        _write(PINNED_FILE, pins)
    return list(pins)


def unpin_team(team: str) -> list[str]:
    pins = [t for t in _read(PINNED_FILE, [])
            if str(t).lower() != str(team or "").strip().lower()]
    _write(PINNED_FILE, pins)
    return list(pins)


# ---------------------------------------------------------------- 10/11. nav + today / by day
def nav_data(fixtures=None, live_events=None, acca=None, brief_ready=False) -> dict:
    """Counts per bottom-bar tab, from real data: today's games, live now,
    acca legs, whether the AI brief is ready."""
    rows = [f for f in (fixtures or []) if isinstance(f, dict)]
    today = _today()
    live = [e for e in (live_events or []) if isinstance(e, dict)]
    legs = 0
    if isinstance(acca, dict):
        legs = len(acca.get("legs") or [])
    return {
        "tabs": {
            "today": {"count": sum(1 for f in rows if _day_of(f.get("start_time")) == today)},
            "calendar": {"count": len(rows)},
            "live": {"count": sum(1 for e in live if e.get("state") == "in")},
            "acca": {"legs": legs,
                     "status": (acca or {}).get("status") if isinstance(acca, dict) else None},
            "ai": {"brief_ready": bool(brief_ready)},
        },
        "at": _now_iso(),
    }


def today_games(fixtures, day=None) -> dict:
    """Today's games as thin cards, pinned teams first when pins exist."""
    day = day or _today()
    pins = {str(t).lower() for t in pinned_teams()}
    rows = [f for f in (fixtures or []) if isinstance(f, dict)
            and _day_of(f.get("start_time")) == day]

    def _key(f):
        home = str(f.get("home") or "").lower()
        away = str(f.get("away") or "").lower()
        pinned = 0 if (home in pins or away in pins) else 1
        return (pinned, str(f.get("start_time") or ""))

    rows.sort(key=_key)
    return {"date": day, "count": len(rows), "pinned_first": bool(pins),
            "games": [game_card(f) for f in rows]}


def games_by_day(fixtures, day) -> dict:
    """Games for one day, grouped by sport, for swipe navigation."""
    day = _day_of(day) or _today()
    by_sport: dict[str, list[dict]] = {}
    for f in (fixtures or []):
        if not isinstance(f, dict) or _day_of(f.get("start_time")) != day:
            continue
        by_sport.setdefault(str(f.get("sport") or "unknown"), []).append(game_card(f))
    for rows in by_sport.values():
        rows.sort(key=lambda c: str(c.get("kickoff") or ""))
    return {"day": day, "count": sum(len(v) for v in by_sport.values()),
            "by_sport": by_sport}


# ---------------------------------------------------------------- 12. search
def _search(query, names, key="name") -> list:
    q = str(query or "").strip().lower()
    if not q:
        return []
    out = []
    for item in (names or []):
        name = item.get(key) if isinstance(item, dict) else str(item)
        if name and q in str(name).lower():
            out.append(item)
        if len(out) >= 20:
            break
    return out


def search_teams(query, teams) -> list:
    """Substring search over the real team list."""
    return _search(query, teams)


def search_fighters(query, fighters) -> list:
    """Substring search over the real fighter list."""
    return _search(query, fighters)


# ---------------------------------------------------------------- 13. filters that persist
def save_filters(filters: dict) -> dict:
    if not isinstance(filters, dict):
        raise ValueError("filters must be an object")
    clean = {str(k): v for k, v in filters.items()}
    _write(FILTERS_FILE, clean)
    return dict(clean)


def load_filters() -> dict:
    saved = _read(FILTERS_FILE, {})
    return dict(saved) if isinstance(saved, dict) else {}


# ---------------------------------------------------------------- 14. pull-to-refresh / live badge
def refresh_status(hub=None, live_view=None) -> dict:
    """Last updated time, live count, 'updating…' state — from the hub."""
    if hub is None:
        from app import live as _live

        live_view = live_view if live_view is not None else _live.view()
        return {"last_updated": None, "live_now": int(live_view.get("live") or 0),
                "state": "live", "refreshing": False,
                "note": "Hub not supplied — live count only."}
    loaded = hub.loaded if hasattr(hub, "loaded") else hub.get("loaded")
    loaded_at = hub.loaded_at if hasattr(hub, "loaded_at") else hub.get("loaded_at")
    refreshing = bool(getattr(hub, "_refreshing", False)) if hasattr(hub, "_refreshing") \
        else bool(hub.get("refreshing", False))
    if live_view is None:
        from app import live as _live

        live_view = _live.view()
    live_now = live_view.get("live")
    if live_now is None:
        live_now = sum(1 for e in (live_view.get("events") or [])
                       if e.get("state") == "in")
    state = "updating…" if (refreshing or not loaded) else "live"
    return {"last_updated": loaded_at, "live_now": int(live_now or 0),
            "state": state, "refreshing": refreshing}


# ---------------------------------------------------------------- 17. quick peek
def quick_peek(fixture_id, fixtures=None) -> dict:
    """One-card summary for a long-press: pick, score, confidence, biggest risk."""
    for f in (fixtures or []):
        if not isinstance(f, dict):
            continue
        if str(f.get("id") or f.get("fixture_id") or "") == str(fixture_id):
            return {"fixture_id": str(fixture_id), "found": True,
                    "home": f.get("home"), "away": f.get("away"),
                    "pick": f.get("pick"),
                    "predicted_score": f.get("predicted_score"),
                    "confidence": f.get("confidence"),
                    "biggest_risk": f.get("biggest_risk")
                                    or "No specific risk recorded for this game."}
    return {"fixture_id": str(fixture_id), "found": False,
            "note": "Fixture not loaded — open Today's Games to refresh."}


# ---------------------------------------------------------------- 18. continue where you left off
def save_position(view: str, fixture_id=None) -> dict:
    pos = {"view": str(view or ""), "fixture_id": fixture_id,
           "at": _now_iso()}
    _write(POSITION_FILE, pos)
    return dict(pos)


def last_position() -> dict:
    pos = _read(POSITION_FILE, {})
    if not isinstance(pos, dict) or not pos.get("view"):
        return {"view": None, "fixture_id": None,
                "note": "No saved position yet — starting at Today."}
    return dict(pos)


# ---------------------------------------------------------------- 19. Add to Home Screen help
def home_screen_help() -> dict:
    """Plain-English Add to Home Screen steps. No public link — the app
    stays private; this only works from the private app link already held."""
    return {
        "private": True,
        "note": "RDK BETS is private — there is no public link. These steps "
                "only work from the private app link you already have.",
        "ios": [
            "Open the private RDK BETS link in Safari.",
            "Tap the Share button (the square with an arrow pointing up).",
            "Scroll down and tap 'Add to Home Screen'.",
            "Tap 'Add' in the top-right corner.",
            "The RDK BETS icon appears on your Home Screen — tap it to open the app.",
        ],
        "android": [
            "Open the private RDK BETS link in Chrome.",
            "Tap the three dots in the top-right corner.",
            "Tap 'Add to Home screen' (or 'Install app' if it appears).",
            "Tap 'Add' to confirm.",
            "The RDK BETS icon appears on your Home Screen — tap it to open the app.",
        ],
    }


# ---------------------------------------------------------------- 20. voice navigation
VOICE_COMMANDS = (
    (("today", "today's games", "todays games", "show today"), "today"),
    (("live", "live scores", "scores"), "live"),
    (("acca", "accumulator"), "acca"),
    (("calendar", "next week", "fixtures"), "calendar"),
    (("ai", "ask", "assistant", "brief"), "ai"),
    (("settings", "more", "options"), "more"),
    (("refresh", "update"), "refresh"),
)


def voice_nav(transcript: str) -> dict:
    """Map a spoken command to a nav target. Unrecognised = no target."""
    heard = str(transcript or "").strip().lower()
    if not heard:
        return {"target": None, "heard": transcript,
                "note": "Nothing heard — try 'show today's games', 'open acca' or 'live scores'."}
    for phrases, target in VOICE_COMMANDS:
        if any(p in heard for p in phrases):
            return {"target": target, "heard": transcript}
    return {"target": None, "heard": transcript,
            "note": "Command not recognised — try 'show today's games', "
                    "'open acca' or 'live scores'."}


# ---------------------------------------------------------------- 21. SKIPPED — colours stay the same
# Per Ricardo (9 Dec 2026): "the colour of the app stays the same". No
# theme() palette function and no theme picker are provided here.


# ---------------------------------------------------------------- 22. home-screen widget data
def widget_data(fixtures=None, live_events=None, acca=None) -> dict:
    """Safest pick, live scores, acca status — for a home-screen widget."""
    rows = [f for f in (fixtures or []) if isinstance(f, dict)]

    def _conf(f):
        try:
            return float(f.get("confidence") or 0)
        except (TypeError, ValueError):
            return 0.0

    picked = [f for f in rows if f.get("pick") is not None]
    safest = max(picked, key=_conf) if picked else None
    live = [{"home": e.get("home"), "away": e.get("away"),
             "score": f"{e.get('score_home')}-{e.get('score_away')}",
             "clock": e.get("clock")}
            for e in (live_events or [])
            if isinstance(e, dict) and e.get("state") == "in"]
    return {
        "safest_pick": ({"home": safest.get("home"), "away": safest.get("away"),
                         "pick": safest.get("pick"),
                         "confidence": _conf(safest),
                         "predicted_score": safest.get("predicted_score")}
                        if safest else None),
        "live_scores": live,
        "live_now": len(live),
        "acca_status": (acca or {}).get("status") if isinstance(acca, dict) else "no acca",
        "at": _now_iso(),
    }


# ---------------------------------------------------------------- 23. calendar sync data
def calendar_events(fixtures, user_teams=None) -> list[dict]:
    """Games with prediction + kick-off as calendar event dicts. No external
    calendar is written — the frontend / user imports these."""
    teams = {str(t).strip().lower() for t in (user_teams or []) if str(t).strip()}
    out = []
    for f in (fixtures or []):
        if not isinstance(f, dict) or not f.get("start_time"):
            continue
        if teams and str(f.get("home") or "").lower() not in teams \
                and str(f.get("away") or "").lower() not in teams:
            continue
        pick = f.get("pick")
        desc = (f"RDK pick: {pick} · " if pick else "RDK pick: not set · ")
        desc += (f"predicted score {f.get('predicted_score')} · " if f.get("predicted_score")
                 else "no predicted score · ")
        desc += (f"confidence {f.get('confidence')}%. " if f.get("confidence") is not None
                 else "confidence not set. ")
        desc += "No live video in this app."
        out.append({"title": f"{f.get('home')} v {f.get('away')} — RDK BETS",
                    "start": f.get("start_time"),
                    "description": desc,
                    "league": f.get("league") or f.get("competition_name")})
    return out


# ---------------------------------------------------------------- 24. TV / where to watch
BROADCASTERS = {
    "premier league": "Sky Sports, TNT Sports and Amazon Prime Video (UK)",
    "champions league": "TNT Sports (UK)",
    "europa league": "TNT Sports (UK)",
    "la liga": "Premier Sports (UK)",
    "serie a": "TNT Sports (UK)",
    "bundesliga": "Sky Sports (UK)",
    "ligue 1": "TNT Sports (UK)",
    "fa cup": "BBC and ITV (UK)",
    "nba": "Sky Sports and NBA League Pass",
    "nfl": "Sky Sports (UK)",
    "championship": "Sky Sports (UK)",
}


def where_to_watch(fixture: dict) -> dict:
    """Broadcaster links only where the league's broadcaster is known in
    code. Unknown = 'broadcaster not listed' — never a guessed link.
    No live video in this app — labelled plainly."""
    f = fixture or {}
    league = str(f.get("league") or f.get("competition_name") or "").strip()
    key = league.lower()
    broadcaster = BROADCASTERS.get(key)
    if broadcaster is None:
        for known, value in BROADCASTERS.items():
            if known in key or key in known:
                broadcaster = value
                break
    return {
        "home": f.get("home"), "away": f.get("away"), "league": league or None,
        "broadcaster": broadcaster or "broadcaster not listed for this league",
        "live_video_in_app": False,
        "note": "No live video in this app — the broadcaster is listed only; "
                "watch on the broadcaster's own service.",
    }


# ---------------------------------------------------------------- 25. private API key
def private_api_key_status() -> dict:
    """Whether a private key is set. The value is never returned."""
    key_set = bool(os.environ.get("RDK_PRIVATE_API_KEY", "").strip()
                   or os.environ.get("RDK_PRIVATE_API_KEY_SHA256", "").strip())
    return {"key_set": key_set,
            "note": "The key value is never returned or logged."}


def api_key_auth(key: str) -> bool:
    """Check a supplied key against the stored hash only. The stored value
    is never returned, logged or compared in plain text beyond hashing."""
    if not key:
        return False
    supplied = hashlib.sha256(str(key).encode()).hexdigest()
    stored_hash = os.environ.get("RDK_PRIVATE_API_KEY_SHA256", "").strip().lower()
    if stored_hash:
        return hmac.compare_digest(supplied, stored_hash)
    stored = os.environ.get("RDK_PRIVATE_API_KEY", "").strip()
    if not stored:
        return False
    return hmac.compare_digest(supplied, hashlib.sha256(stored.encode()).hexdigest())


# ---------------------------------------------------------------- 26. auto-backup
BACKUP_FILES = (
    ("locks", "locked_predictions.json", "backup_locked_predictions.json"),
    ("lessons", "lessons.json", "backup_lessons.json"),
    ("bankroll", "paper_bankroll.json", "backup_paper_bankroll.json"),
)
BACKUP_INTERVAL_SECONDS = 3600


def backup_status() -> dict:
    status = _read(BACKUP_STATUS_FILE, {})
    if not isinstance(status, dict) or not status.get("at"):
        return {"last_backup": None, "rows_backed_up": 0,
                "backend": storage.status().get("backend"),
                "note": "No backup has run yet."}
    return {"last_backup": status.get("at"),
            "rows_backed_up": status.get("rows_backed_up", 0),
            "backend": storage.status().get("backend")}


def run_backup(force: bool = False) -> dict:
    """Hourly backup of locks / lessons / bankroll. ``app.storage.write``
    already mirrors to Postgres when DATABASE_URL is set, so the backup
    copies land in the same mirror. Skips when the last backup is under
    an hour old unless forced."""
    last = _read(BACKUP_STATUS_FILE, {})
    if not force and isinstance(last, dict) and last.get("at"):
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(
                str(last["at"]).replace("Z", "+00:00"))).total_seconds()
        except ValueError:
            age = BACKUP_INTERVAL_SECONDS + 1
        if age < BACKUP_INTERVAL_SECONDS:
            return {"backed_up": False,
                    "reason": f"Last backup was {int(age // 60)} minute(s) ago — "
                              "hourly backup not due yet.",
                    "last_backup": last.get("at")}
    counts, total = {}, 0
    for label, src, dest in BACKUP_FILES:
        data = storage.read(src, {} if label in ("locks", "bankroll") else [])
        if isinstance(data, dict):
            n = len(data.get("bets", data)) if label == "bankroll" else len(data)
        elif isinstance(data, list):
            n = len(data)
        else:
            n = 0
        counts[label] = n
        total += n
        storage.write(dest, data)
    now = _now_iso()
    _write(BACKUP_STATUS_FILE,
           {"at": now, "rows_backed_up": total, "counts": counts})
    return {"backed_up": True, "rows_backed_up": total, "counts": counts,
            "at": now, "backend": storage.status().get("backend")}


# ---------------------------------------------------------------- 27. one-tap share card
def share_card(fixture: dict) -> dict:
    """A clean card dict for private sharing. No public link is created."""
    f = fixture or {}
    why = f.get("why") or (
        f"Pick: {f.get('pick')} at {f.get('confidence')}% confidence."
        if f.get("pick") is not None else
        "No pick recorded for this game.")
    return {
        "title": f"{f.get('home')} v {f.get('away')}",
        "league": f.get("league") or f.get("competition_name"),
        "kickoff": f.get("start_time"),
        "predicted_score": f.get("predicted_score"),
        "pick": f.get("pick"),
        "confidence": f.get("confidence"),
        "why": why,
        "note": "Private share — no public link is created.",
    }


# ---------------------------------------------------------------- section buttons
# "Buttons yes" (Ricardo, 9 Dec 2026): every section gets its own special
# buttons that select / filter that section. The buttons are backed by
# apply_filter() below — real filters over real data, never dead buttons.
# They are large (48px tap targets) for phone use and use the app's
# existing colours exactly as they are: no colour value appears anywhere
# in this spec, and there is no recolour and no picker.
SECTIONS = ("today", "calendar", "live", "acca", "ai", "godmode",
            "zeus", "helix", "analysis", "boxing")
FILTER_KINDS = ("league", "market", "confidence", "sport", "all")
DEFAULT_LEAGUES = ("Premier League", "La Liga", "Champions League", "Serie A")
DEFAULT_SPORTS = ("football", "basketball", "american_football", "ice_hockey",
                  "baseball", "tennis", "boxing", "mma", "cricket")
MARKET_BUTTONS = (
    ("Over 1.5 goals", "over15"),
    ("BTTS — Yes", "btts"),
    ("Over 2.5 goals", "over25"),
    ("Under 2.5 goals", "under25"),
    ("Double Chance", "double_chance"),
)
CONFIDENCE_BUTTONS = (
    ("70%+ confidence", 70),
    ("80%+ confidence", 80),
)


def _button(label: str, kind: str, value=None) -> dict:
    return {"label": label, "filter": {"kind": kind, "value": value},
            "size": "large", "tap_target_px": 48}


def _league_buttons(leagues) -> list[dict]:
    return [_button(league, "league", league) for league in (leagues or DEFAULT_LEAGUES)]


def _sport_buttons(sports) -> list[dict]:
    return [_button(str(s).replace("_", " ").title(), "sport", s)
            for s in (sports or DEFAULT_SPORTS)]


def _market_buttons() -> list[dict]:
    return [_button(label, "market", value) for label, value in MARKET_BUTTONS]


def _confidence_buttons() -> list[dict]:
    return [_button(label, "confidence", value) for label, value in CONFIDENCE_BUTTONS]


def section_buttons(leagues=None, sports=None) -> dict:
    """Button spec per section: label, filter and target for every button.
    League / sport buttons are built from the supplied real lists when the
    caller passes them, otherwise from the default set above. Colours are
    deliberately absent from this spec — the app's existing colours stay
    exactly the same."""
    show_all = _button("Show all", "all", None)
    return {
        "today": {"id": "today", "label": "Today",
                  "buttons": [show_all] + _league_buttons(leagues)
                  + _confidence_buttons() + _market_buttons()},
        "calendar": {"id": "calendar", "label": "Calendar",
                     "buttons": [show_all] + _sport_buttons(sports)
                     + _league_buttons(leagues)},
        "live": {"id": "live", "label": "Live",
                 "buttons": [show_all] + _sport_buttons(sports)
                 + _league_buttons(leagues)},
        "acca": {"id": "acca", "label": "Acca",
                 "buttons": [show_all] + _market_buttons() + _confidence_buttons()},
        "ai": {"id": "ai", "label": "AI",
               "buttons": [show_all] + _confidence_buttons() + _market_buttons()},
        "godmode": {"id": "godmode", "label": "God Mode",
                    "buttons": [show_all] + _confidence_buttons()
                    + _market_buttons() + _sport_buttons(sports)},
        "zeus": {"id": "zeus", "label": "ZEUS",
                 "buttons": [show_all] + _market_buttons() + _confidence_buttons()},
        "helix": {"id": "helix", "label": "HELIX",
                  "buttons": [show_all] + _confidence_buttons()
                  + _market_buttons() + _sport_buttons(sports)},
        "analysis": {"id": "analysis", "label": "Analysis",
                     "buttons": [show_all] + _league_buttons(leagues)
                     + _market_buttons()},
        "boxing": {"id": "boxing", "label": "Boxing",
                   "buttons": [show_all] + _confidence_buttons()
                   + [_button("Boxing", "sport", "boxing"),
                      _button("MMA", "sport", "mma")]},
    }


# ------------------------------------------------------- filter application
_MARKET_KEYS = {
    "over15": {"o15", "over15"},
    "btts": {"btts_y", "btts_n", "btts"},
    "over25": {"o25", "over25"},
    "under25": {"u25", "under25"},
    "double_chance": {"1X", "X2", "double_chance"},
    "1x2": {"home", "draw", "away"},
}


def _item_league(item: dict):
    return item.get("league") or item.get("competition_name") or item.get("competition")


def _item_conf_pct(item: dict):
    if item.get("confidence") is not None:
        try:
            return float(item["confidence"])
        except (TypeError, ValueError):
            return None
    if item.get("probability") is not None:
        try:
            return float(item["probability"]) * 100.0
        except (TypeError, ValueError):
            return None
    return None


def _item_market_keys(item: dict) -> set:
    keys = set()
    if item.get("key"):
        keys.add(str(item["key"]))
    markets = item.get("markets")
    if isinstance(markets, dict):
        keys.update(str(k) for k in markets)
    chips = item.get("chips")
    if isinstance(chips, dict):
        if chips.get("btts_pct") is not None:
            keys.add("btts_y")
        if chips.get("over25_pct") is not None:
            keys.add("o25")
        if chips.get("under25_pct") is not None:
            keys.add("u25")
        for side in ("home", "draw", "away"):
            if chips.get(f"{side}_pct") is not None:
                keys.add(side)
    if item.get("btts_pct") is not None:
        keys.add("btts_y")
    if item.get("over25_pct") is not None:
        keys.add("o25")
    if item.get("under25_pct") is not None:
        keys.add("u25")
    if item.get("over15_pct") is not None:
        keys.add("o15")
    return keys


def apply_filter(section: str, filter_: dict, items) -> list:
    """Actually filter fixtures / candidates for one section's button.
    ``filter_`` is a button's ``filter`` dict: kind league / market /
    confidence / sport / all. Raises ValueError on an unknown section,
    kind or market value — a dead button must fail loudly, not silently
    return the wrong subset."""
    if section not in SECTIONS:
        raise ValueError(f"Unknown section '{section}' — known sections: "
                         f"{', '.join(SECTIONS)}")
    if not isinstance(filter_, dict) or filter_.get("kind") not in FILTER_KINDS:
        raise ValueError(f"Unknown filter kind '{(filter_ or {}).get('kind')}' — "
                         f"known kinds: {', '.join(FILTER_KINDS)}")
    rows = [i for i in (items or []) if isinstance(i, dict)]
    kind, value = filter_["kind"], filter_.get("value")
    if kind == "all":
        return list(rows)
    if kind == "league":
        wanted = str(value or "").strip().lower()
        return [i for i in rows if str(_item_league(i) or "").strip().lower() == wanted]
    if kind == "sport":
        wanted = str(value or "").strip().lower()
        return [i for i in rows if str(i.get("sport") or "").strip().lower() == wanted]
    if kind == "confidence":
        try:
            threshold = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"Confidence filter needs a number, got {value!r}") from None
        if threshold <= 1.0:
            threshold *= 100.0
        return [i for i in rows
                if (_item_conf_pct(i) is not None and _item_conf_pct(i) >= threshold)]
    if kind == "market":
        wanted = _MARKET_KEYS.get(str(value or "").strip().lower())
        if wanted is None:
            raise ValueError(f"Unknown market '{value}' — known markets: "
                             f"{', '.join(sorted(_MARKET_KEYS))}")
        return [i for i in rows if _item_market_keys(i) & wanted]
    return list(rows)  # pragma: no cover — kinds are validated above
