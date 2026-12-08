"""Download ESPN's all-soccer scoreboard day by day (free, no key) into compact JSON lines.

    python scripts/fetch_espn_soccer.py --data-dir /workspace/rdk-train-data --start 2010-07-01

Each line: date, league uid/name, home/away names and ids, score, venue city/country,
goal minutes per side and red cards. Used for fixture congestion (cups and Europe),
midweek European fatigue and late-goal patterns. Days already saved are skipped.
"""

from __future__ import annotations

import argparse
import gzip
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import httpx

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.espn_soccer import compact  # noqa: E402

URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard?dates={d}"


def fetch_day(day: date, out_dir: Path, client: httpx.Client) -> int:
    path = out_dir / f"{day:%Y}" / f"{day:%Y%m%d}.json.gz"
    if path.exists() and day < date.today() - timedelta(days=3):
        return -1
    for attempt in range(4):
        try:
            r = client.get(URL.format(d=f"{day:%Y%m%d}"), timeout=30)
            r.raise_for_status()
            rows = [c for c in (compact(e) for e in r.json().get("events", [])) if c]
            path.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(path, "wt") as f:
                json.dump(rows, f)
            return len(rows)
        except Exception as exc:  # noqa: BLE001
            time.sleep(2 + attempt * 4)
            err = exc
    print(f"failed {day}: {err}", flush=True)
    return 0


def load_all(data_dir: Path) -> list[dict]:
    rows = []
    for path in sorted((data_dir / "espn_soccer").glob("*/*.json.gz")):
        with gzip.open(path, "rt") as f:
            rows.extend(json.load(f))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/workspace/rdk-train-data")
    ap.add_argument("--start", default="2010-07-01")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    out = Path(args.data_dir) / "espn_soccer"
    start = date.fromisoformat(args.start)
    days = [start + timedelta(days=i) for i in range((date.today() - start).days + 1)]
    done = total = 0
    with httpx.Client(headers={"User-Agent": "RDK-BETS-research/1.0"}) as client, ThreadPoolExecutor(args.workers) as pool:
        for n in pool.map(lambda d: fetch_day(d, out, client), days):
            done += 1
            total += max(n, 0)
            if done % 200 == 0:
                print(f"{done}/{len(days)} days, {total} new matches", flush=True)
    print(f"finished {done} days, {total} new matches", flush=True)


if __name__ == "__main__":
    main()
