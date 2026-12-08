"""Live scores from ESPN's free public scoreboards (no key).

Polled every 45s while someone has the app open (any /api/live call in the last
5 minutes), otherwise every 10 minutes, so the free instance stays light.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

import httpx

log = logging.getLogger("rdk.live")
BOARDS = {
    "football": "soccer/all",
    "basketball": "basketball/nba",
    "ice_hockey": "hockey/nhl",
    "american_football": "football/nfl",
    "baseball": "baseball/mlb",
}
URL = "https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard"
ACTIVE_WINDOW = 300
FAST, SLOW = 45, 600
_state: dict = {"events": [], "at": None, "last_view": 0.0, "last_poll": 0.0, "error": None, "polls": 0}
_lock = threading.Lock()


def _event(sport: str, ev: dict) -> dict | None:
    comp = (ev.get("competitions") or [{}])[0]
    st = (comp.get("status") or ev.get("status") or {})
    kind = (st.get("type") or {})
    state = kind.get("state")  # pre / in / post
    if state not in ("in", "post"):
        return None
    sides = {c.get("homeAway"): c for c in comp.get("competitors", [])}
    if "home" not in sides or "away" not in sides:
        return None
    uid = ev.get("uid", "")
    return {
        "sport": sport, "id": ev.get("id"), "league": uid.split("~l:")[1].split("~")[0] if "~l:" in uid else "",
        "home": sides["home"]["team"].get("displayName"), "away": sides["away"]["team"].get("displayName"),
        "home_short": sides["home"]["team"].get("shortDisplayName"), "away_short": sides["away"]["team"].get("shortDisplayName"),
        "score_home": sides["home"].get("score"), "score_away": sides["away"].get("score"),
        "state": state, "clock": st.get("displayClock"), "detail": kind.get("shortDetail") or kind.get("detail"),
        "start": ev.get("date"),
    }


def poll() -> list[dict]:
    events: list[dict] = []
    errors = []
    with httpx.Client(timeout=12, headers={"User-Agent": "RDK-BETS/1.0"}) as client:
        for sport, path in BOARDS.items():
            try:
                r = client.get(URL.format(path=path))
                r.raise_for_status()
                for ev in r.json().get("events", []) or []:
                    row = _event(sport, ev)
                    if row:
                        events.append(row)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{sport}: {type(exc).__name__}")
    # In-play first, then the most recent finishes.
    events.sort(key=lambda e: (e["state"] != "in", e.get("start") or ""))
    with _lock:
        _state.update(events=events, at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      last_poll=time.time(), error="; ".join(errors) or None, polls=_state["polls"] + 1)
    return events


def due() -> bool:
    gap = FAST if time.time() - _state["last_view"] < ACTIVE_WINDOW else SLOW
    return time.time() - _state["last_poll"] >= gap


def view() -> dict:
    _state["last_view"] = time.time()
    with _lock:
        ev = list(_state["events"])
    return {"at": _state["at"], "live": sum(1 for e in ev if e["state"] == "in"), "events": ev[:300],
            "poll_seconds": FAST, "error": _state["error"]}


def status() -> dict:
    return {"at": _state["at"], "events": len(_state["events"]), "polls": _state["polls"], "error": _state["error"]}
