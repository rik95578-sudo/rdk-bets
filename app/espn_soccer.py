"""ESPN all-soccer scoreboard (free, no key): recent cup/European/league matches with goal minutes.

Used live for fixture congestion, midweek European fatigue and late-goal patterns.
Past days are cached on disk (and are immutable), so a restart only refetches what's missing.
"""

from __future__ import annotations

import gzip
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx

from app.config import settings

log = logging.getLogger("rdk.espn_soccer")
URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard?dates={d}"


def _minute(detail: dict) -> float | None:
    try:
        return float(detail["clock"]["value"]) / 60.0
    except (KeyError, TypeError, ValueError):
        return None


def compact(event: dict) -> dict | None:
    comp = (event.get("competitions") or [{}])[0]
    if not (comp.get("status", {}).get("type", {}).get("completed")):
        return None
    sides = {c.get("homeAway"): c for c in comp.get("competitors", [])}
    if "home" not in sides or "away" not in sides:
        return None
    hid, aid = sides["home"]["team"]["id"], sides["away"]["team"]["id"]
    goals = {"h": [], "a": []}
    reds = {"h": 0, "a": 0}
    for d in comp.get("details", []) or []:
        tid = (d.get("team") or {}).get("id")
        side = "h" if tid == hid else "a" if tid == aid else None
        if side is None or d.get("shootout"):
            continue
        if d.get("scoringPlay"):
            m = _minute(d)
            # An own goal is credited to the team that benefits in ESPN's feed.
            if m is not None:
                goals[side].append(round(m, 1))
        if d.get("redCard"):
            reds[side] += 1
    uid = event.get("uid", "")
    league = uid.split("~")[1][2:] if "~l:" in uid else ""
    venue = comp.get("venue") or {}
    return {
        "id": event.get("id"), "start": event.get("date"), "league": league,
        "note": comp.get("altGameNote") or "",
        "home": sides["home"]["team"].get("displayName"), "away": sides["away"]["team"].get("displayName"),
        "hid": hid, "aid": aid, "hs": sides["home"].get("score"), "as": sides["away"].get("score"),
        "city": (venue.get("address") or {}).get("city"), "country": (venue.get("address") or {}).get("country"),
        "venue": venue.get("fullName"), "neutral": bool(comp.get("neutralSite")),
        "gh": goals["h"], "ga": goals["a"], "rh": reds["h"], "ra": reds["a"],
    }



def recent(days: int = 70) -> list[dict]:
    """Completed matches over the last `days` days, newest data refetched for the last 3 days."""
    folder = settings.cache_dir / "espn_soccer"
    folder.mkdir(parents=True, exist_ok=True)
    today = date.today()

    from app import storage

    def one(day: date) -> list[dict]:
        path = folder / f"{day:%Y%m%d}.json.gz"
        settled = day < today - timedelta(days=3)
        if path.exists() and settled:
            try:
                return json.loads(gzip.decompress(path.read_bytes()))
            except Exception:  # noqa: BLE001
                pass
        if settled and storage.enabled():
            # Past days never change: the compact rows are kept in the database so a
            # restart (Render wipes the disk) doesn't download the big scoreboards again.
            saved = storage.read(f"espn_soccer_{day:%Y%m%d}.json", None)
            if isinstance(saved, list):
                return saved
        try:
            r = httpx.get(URL.format(d=f"{day:%Y%m%d}"), timeout=20, headers={"User-Agent": "RDK-BETS/1.0"})
            r.raise_for_status()
            events = r.json().get("events", [])
            del r
            rows = [c for c in (compact(e) for e in events) if c]
            del events
            path.write_bytes(gzip.compress(json.dumps(rows).encode()))
            if settled and storage.enabled():
                storage.write(f"espn_soccer_{day:%Y%m%d}.json", rows)
            return rows
        except Exception as exc:  # noqa: BLE001
            log.info("espn %s failed: %s", day, exc)
            return []

    out: list[dict] = []
    with ThreadPoolExecutor(1) as pool:  # each day is several MB of JSON; one at a time keeps memory low
        for rows in pool.map(one, [today - timedelta(days=i) for i in range(days, -1, -1)]):
            out.extend(rows)
    return out
