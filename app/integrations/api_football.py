"""API-Football (API_FOOTBALL_KEY): lineups, injuries, player importance, xG, set-piece takers.

Free plan = 100 requests a day AND (checked 8 Dec 2026) only seasons 2022-2024, so current
lineups and injuries are not available on it. The module checks the plan once a day with
one request and stays idle when the current season is not covered. On a plan that covers
it, it spends a fixed daily budget on the top leagues' fixtures that kick off within
2 hours (lineups), injuries once per fixture day, and player stats once a week per team.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime, timezone

import httpx

from app import storage

log = logging.getLogger("rdk.api_football")
BASE = "https://v3.football.api-sports.io"
DAILY_BUDGET = 90
TOP = {"E0": 39, "SP1": 140, "I1": 135, "D1": 78, "F1": 61, "UCL": 2}
_lock = threading.Lock()


def enabled() -> bool:
    return bool(os.environ.get("API_FOOTBALL_KEY", "").strip())


def _state() -> dict:
    return storage.read("api_football_state.json", {"day": None, "used": 0, "plan_ok": None, "plan_checked": 0, "note": None})


def _get(path: str, params: dict, st: dict) -> dict | None:
    today = datetime.now(timezone.utc).date().isoformat()
    if st.get("day") != today:
        st["day"], st["used"] = today, 0
    if st["used"] >= DAILY_BUDGET:
        return None
    st["used"] += 1
    try:
        r = httpx.get(BASE + path, params=params, timeout=20, headers={"x-apisports-key": os.environ["API_FOOTBALL_KEY"].strip()})
        data = r.json()
    except Exception as exc:  # noqa: BLE001
        st["note"] = f"request failed: {type(exc).__name__}"
        return None
    if data.get("errors"):
        st["note"] = str(data["errors"])[:200]
        return None
    return data


def check_plan() -> dict:
    """One request a day: does the key's plan include the current season?"""
    if not enabled():
        return {"enabled": False}
    with _lock:
        st = _state()
        if time.time() - st.get("plan_checked", 0) < 86400 and st.get("plan_ok") is not None:
            return status()
        season = date.today().year if date.today().month >= 7 else date.today().year - 1
        data = _get("/fixtures", {"league": 39, "season": season, "next": 1}, st)
        st["plan_ok"] = bool(data and data.get("results"))
        st["plan_checked"] = time.time()
        if not st["plan_ok"] and not st.get("note"):
            st["note"] = "current season not returned"
        storage.write("api_football_state.json", st)
    return status()


def status() -> dict:
    if not enabled():
        return {"enabled": False}
    st = _state()
    return {"enabled": True, "current_season_access": st.get("plan_ok"), "requests_today": st.get("used"),
            "daily_budget": DAILY_BUDGET, "note": st.get("note")}


def team_news(fixture_id: int) -> dict | None:
    """Injuries + lineups for one API-Football fixture id (cached per fixture)."""
    if not enabled() or not _state().get("plan_ok"):
        return None
    cache = storage.read("api_football_news.json", {})
    key = str(fixture_id)
    if key in cache and time.time() - cache[key].get("at", 0) < 3 * 3600:
        return cache[key]
    with _lock:
        st = _state()
        inj = _get("/injuries", {"fixture": fixture_id}, st)
        lin = _get("/fixtures/lineups", {"fixture": fixture_id}, st)
        stats = _get("/fixtures/statistics", {"fixture": fixture_id}, st)
        storage.write("api_football_state.json", st)
    out = {"at": time.time(), "injuries": [], "lineups": [], "xg": {}}
    for row in (inj or {}).get("response", []):
        out["injuries"].append({"team": row["team"]["name"], "player": row["player"]["name"], "type": row["player"].get("type"),
                                "reason": row["player"].get("reason")})
    for row in (lin or {}).get("response", []):
        out["lineups"].append({"team": row["team"]["name"], "formation": row.get("formation"),
                               "xi": [p["player"]["name"] for p in row.get("startXI", [])]})
    for row in (stats or {}).get("response", []):
        for s in row.get("statistics", []):
            if s.get("type") == "expected_goals":
                out["xg"][row["team"]["name"]] = s.get("value")
    cache[key] = out
    storage.write("api_football_news.json", dict(list(cache.items())[-200:]))
    return out


def absence_weight(injuries: list[dict], importance: dict[str, float]) -> float:
    """Sum of missing players' importance (share of team minutes x goal involvement), 0..~1.5."""
    return round(sum(importance.get(i["player"], 0.05) for i in injuries if i.get("type") != "Questionable"), 3)
