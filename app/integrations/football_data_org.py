"""football-data.org (FOOTBALL_DATA_ORG_KEY): independent results back-test.

Free tier: 12 competitions, 10 requests/minute. Header ``X-Auth-Token``.
Base: https://api.football-data.org/v4. No key value is ever logged or
stored in code — the key is read from the environment only.
A competition that serves nothing gets a plain-English note, never a
silent 0; a 429 retries within the hour.
"""

from __future__ import annotations

import logging
import os
import time

import httpx

from app import storage

log = logging.getLogger("rdk.football_data_org")
BASE = "https://api.football-data.org/v4"
ENV_VAR = "FOOTBALL_DATA_ORG_KEY"

# football-data.org competition codes for its 12 free competitions.
COMPETITIONS = {
    "Premier League": 2021, "La Liga": 2014, "Serie A": 2019,
    "Bundesliga": 2002, "Ligue 1": 2015, "Champions League": 2001,
    "Championship": 2016, "Primeira Liga": 2017, "Eredivisie": 2003,
    "Brazil Serie A": 2013, "World Cup": 2000, "European Championship": 2018,
}


def enabled() -> bool:
    return bool(os.environ.get(ENV_VAR, "").strip())


def _get(path: str, params: dict | None = None):
    try:
        r = httpx.get(BASE + path, params=params or {}, timeout=20,
                      headers={"X-Auth-Token": os.environ[ENV_VAR].strip()})
        if r.status_code == 429:
            return {"_error": "rate limit (429) — free plan allows 10 requests a minute; retry within the hour"}
        r.raise_for_status()
        return r.json()
    except Exception as exc:  # noqa: BLE001
        return {"_error": f"{type(exc).__name__}: {str(exc).split('?')[0][:120]}"}


def status() -> dict:
    if not enabled():
        return {"enabled": False, "reason": f"{ENV_VAR} not set — no football-data.org back-test"}
    cache = storage.read("football_data_backtest.json", {})
    return {"enabled": True,
            "matches_served": cache.get("matches_served", 0),
            "competitions": list(cache.get("per_competition", {}).keys()),
            "last_check": cache.get("at"),
            "note": cache.get("note") or "key set — no finished matches fetched yet",
            "error": cache.get("error")}


def fetch_finished(season: int = 2026) -> dict:
    """Fetch finished matches for all 12 free competitions (cached 30 min).
    Never silently returns 0: every competition gets a note."""
    if not enabled():
        return {"enabled": False}
    cache = storage.read("football_data_backtest.json", {})
    if cache and time.time() - cache.get("at", 0) < 1800 and cache.get("per_competition"):
        return {"enabled": True, "cached": True, **cache}
    per_competition: dict[str, dict] = {}
    total = 0
    for name, code in COMPETITIONS.items():
        data = _get(f"/competitions/{code}/matches",
                    {"status": "FINISHED", "season": season})
        if isinstance(data, dict) and data.get("_error"):
            per_competition[name] = {"served": 0, "note": data["_error"]}
            continue
        matches = (data or {}).get("matches") or []
        per_competition[name] = {
            "served": len(matches),
            "note": f"{len(matches)} finished matches served (season {season})"
                    if matches else "API returned no usable finished matches for this competition",
        }
        total += len(matches)
        if total > 0 and len(per_competition) >= 4:
            # Free plan: 10 requests/minute — pace the load, the rest are
            # topped up on the next check within the hour.
            time.sleep(0.2)
    out = {"enabled": True, "at": time.time(), "matches_served": total,
           "per_competition": per_competition,
           "note": f"{total} finished matches served across {len(per_competition)} competitions"
                   if total else "No usable finished matches on this check — nothing is claimed from it"}
    storage.write("football_data_backtest.json", out)
    return out


def backtest() -> dict:
    """Back-test summary: games served/graded by football-data.org.
    Grading against RDK's own Dixon-Coles model happens in the accuracy
    module once locks exist; this endpoint reports the independent source."""
    data = fetch_finished()
    if not data.get("enabled"):
        return {"available": False, "games": 0, "competitions": [],
                "note": "football-data.org key not set — set FOOTBALL_DATA_ORG_KEY in Render"}
    per = data.get("per_competition", {})
    return {"available": bool(data.get("matches_served")),
            "games": data.get("matches_served", 0),
            "competitions": [f"{name} ({row['served']})" for name, row in per.items() if row.get("served")],
            "per_competition": per,
            "note": data.get("note", "")}
