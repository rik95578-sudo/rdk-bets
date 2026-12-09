"""Persistent football history cache.

Render's free disk is wiped on every deploy, and the .co.uk zips are
unreachable from Render — so a cold start used to have only the current
season (~15 rounds) from football-data.org. This cache stores finished
matches in ``app.storage`` (Postgres ``rdk_kv`` mirror when DATABASE_URL
is set), so fitted history survives deploys and accumulates season over
season instead of restarting from ~15 rounds every time.

Rows are plain dicts with date/competition/home/away/hg/ag. The cache is
capped at 20,000 rows, most recent first, and merges are deduplicated on
(date, competition, home, away).
"""

from __future__ import annotations

from app import storage

FILE = "football_history_cache.json"
MAX_ROWS = 20000


def _key(row: dict) -> tuple:
    return (str(row.get("date")), str(row.get("competition")),
            str(row.get("home")).strip().lower(), str(row.get("away")).strip().lower())


def load() -> list[dict]:
    rows = storage.read(FILE, [])
    return [r for r in rows if isinstance(r, dict) and r.get("home") and r.get("away")]


def save(rows: list[dict]) -> int:
    clean = []
    seen: set[tuple] = set()
    for row in rows or []:
        if not isinstance(row, dict) or row.get("home") is None or row.get("away") is None:
            continue
        key = _key(row)
        if key in seen:
            continue
        seen.add(key)
        clean.append({"date": str(row.get("date")), "competition": str(row.get("competition")),
                      "home": row.get("home"), "away": row.get("away"),
                      "hg": int(row.get("hg") or 0), "ag": int(row.get("ag") or 0)})
    clean.sort(key=lambda r: r["date"])
    storage.write(FILE, clean[-MAX_ROWS:])
    return len(clean[-MAX_ROWS:])


def merge(new_rows: list[dict]) -> list[dict]:
    """Merge fresh rows into the cache and return the combined history."""
    combined = load() + list(new_rows or [])
    save(combined)
    return load()


def status() -> dict:
    rows = load()
    comps: dict[str, int] = {}
    for row in rows:
        comps[row.get("competition", "?")] = comps.get(row.get("competition", "?"), 0) + 1
    return {"rows": len(rows), "competitions": len(comps),
            "through": rows[-1]["date"] if rows else None,
            "backend": storage.status().get("backend"),
            "note": "History survives deploys via the Postgres mirror when "
                    "DATABASE_URL is set; on local disk only otherwise."}
