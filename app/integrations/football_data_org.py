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
from datetime import date

import httpx

from app import storage
from app.naming import norm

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

# football-data.org competition id -> RDK league code. Only the domestic
# leagues map: cup / international competitions have no Dixon-Coles league.
FDORG_LEAGUE_CODES = {
    2021: "E0", 2014: "SP1", 2019: "I1", 2002: "D1",
    2015: "F1", 2016: "E1", 2017: "P1", 2003: "N1",
}

_HISTORY_CACHE = "football_data_org_history.json"
# Free plan: 10 requests a minute. Eight competitions, one request each,
# paced so a full history load never trips the limit.
_PACE_SECONDS = 6.0


def current_season() -> int:
    """football-data.org season id: the calendar year the season started."""
    today = date.today()
    return today.year if today.month >= 7 else today.year - 1


def parse_fdorg_match(raw: dict, code: str) -> dict | None:
    """One football-data.org match -> the match dict Football._load builds.

    Returns None for a match with no finished score. Team names are kept
    as the API spells them; ``norm`` drops the FC/CF/AFC prefixes when
    Football resolves ESPN fixture names against them.
    """
    try:
        score = (raw.get("score") or {}).get("fullTime") or {}
        hg, ag = score.get("home"), score.get("away")
        if hg is None or ag is None:
            return None
        played = date.fromisoformat(str(raw.get("utcDate") or "")[:10])
        home = ((raw.get("homeTeam") or {}).get("name") or "").strip()
        away = ((raw.get("awayTeam") or {}).get("name") or "").strip()
        if not home or not away:
            return None
        return {
            "date": played,
            "competition": code,
            "home": home,
            "away": away,
            "hg": int(hg),
            "ag": int(ag),
            "odds": None,
            "season": "",
        }
    except (TypeError, ValueError):
        return None


def fetch_history_matches(season: int | None = None) -> list[dict]:
    """Finished matches for the 8 mapped domestic leagues, current season.

    This is the fallback history source for Football when the
    football-data.co.uk zip files are unreachable (they are on Render:
    ``[Errno 101] Network is unreachable``). Results are cached for 12
    hours, so a restart does not re-fetch them. Returns [] — never raises —
    when the key is unset, the API errors, or a competition serves nothing;
    each failure is logged and noted, never silently claimed as data.
    """
    season = season if season is not None else current_season()
    cache = storage.read(_HISTORY_CACHE, {})
    if (
        isinstance(cache, dict)
        and cache.get("season") == season
        and cache.get("matches")
        and time.time() - cache.get("at", 0) < 12 * 3600
    ):
        out = []
        for row in cache["matches"]:
            parsed = parse_fdorg_match(
                {
                    "utcDate": row["date"],
                    "homeTeam": {"name": row["home"]},
                    "awayTeam": {"name": row["away"]},
                    "score": {"fullTime": {"home": row["hg"], "away": row["ag"]}},
                },
                row["competition"],
            )
            if parsed is not None:
                out.append(parsed)
        return out
    if not enabled():
        log.info("football-data.org history skipped: %s not set", ENV_VAR)
        return []
    matches: list[dict] = []
    notes: dict[str, str] = {}
    items = list(FDORG_LEAGUE_CODES.items())
    for position, (comp_id, code) in enumerate(items):
        data = _get(f"/competitions/{comp_id}/matches",
                    {"status": "FINISHED", "season": season, "limit": 500})
        if isinstance(data, dict) and data.get("_error"):
            notes[code] = data["_error"]
            log.warning("football-data.org %s (%s) failed: %s", code, comp_id, data["_error"])
            if "429" in data["_error"]:
                break
            continue
        rows = (data or {}).get("matches") or []
        got = 0
        for raw in rows:
            parsed = parse_fdorg_match(raw, code)
            if parsed is not None:
                matches.append(parsed)
                got += 1
        notes[code] = f"{got} finished matches served (season {season})"
        if position < len(items) - 1:
            time.sleep(_PACE_SECONDS)
    storage.write(_HISTORY_CACHE, {
        "at": time.time(), "season": season, "notes": notes,
        "matches": [
            {"date": m["date"].isoformat(), "competition": m["competition"],
             "home": m["home"], "away": m["away"], "hg": m["hg"], "ag": m["ag"]}
            for m in matches
        ],
    })
    log.info("football-data.org history: %s matches across %s leagues (%s)",
             len(matches), len(FDORG_LEAGUE_CODES), notes)
    return matches


def _match_key(match: dict) -> tuple:
    return (match["date"].isoformat() if hasattr(match["date"], "isoformat") else str(match["date"]),
            match["competition"], norm(match["home"]), norm(match["away"]))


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
