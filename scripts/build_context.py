"""Build the small context tables the models and the live app share (free, no key).

    python scripts/build_context.py --data-dir /workspace/rdk-train-data

Writes (committed, small):
  data/context/stadiums.json  football-data team name -> Wikidata club, ground lat/lon, altitude, country,
                              nearest Meteostat weather station
  data/context/managers.json  football-data team name -> head-coach start dates (Wikidata P286)
  data/context/espn_names.json football-data team name -> ESPN team id (from matched fixtures)
Raw inputs stay in --data-dir: Wikidata club dump, Meteostat station list and daily files.
"""

from __future__ import annotations

import argparse
import difflib
import gzip
import json
import math
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "context"
UA = {"User-Agent": "RDK-BETS-research/1.0 (https://github.com/rik95578-sudo/rdk-bets)"}

LEAGUE_COUNTRY = {"E": "GB", "SC": "GB", "D": "DE", "I": "IT", "SP": "ES", "F": "FR", "N": "NL", "B": "BE", "P": "PT",
                  "T": "TR", "G": "GR"}
EXTRA_COUNTRY = {"ARG": "AR", "AUT": "AT", "BRA": "BR", "CHN": "CN", "DNK": "DK", "FIN": "FI", "IRL": "IE", "JPN": "JP",
                 "MEX": "MX", "NOR": "NO", "POL": "PL", "ROU": "RO", "RUS": "RU", "SWE": "SE", "SWZ": "CH", "USA": "US"}

ABBREV = {
    "man": "manchester", "utd": "united", "nott'm": "nottingham", "nottm": "nottingham", "weds": "wednesday",
    "wolves": "wolverhampton wanderers", "qpr": "queens park rangers", "brom": "bromwich", "sp": "sporting",
    "ath": "athletic", "ein": "eintracht", "m'gladbach": "monchengladbach", "mgladbach": "monchengladbach",
    "dortmund": "borussia dortmund", "leverkusen": "bayer leverkusen", "psg": "paris saint germain",
    "st": "saint", "inter": "internazionale", "spurs": "tottenham", "sociedad": "real sociedad", "betis": "real betis",
    "la": "los angeles", "ny": "new york", "dc": "d.c.", "ad": "", "fc": "", "afc": "", "cf": "", "sc": "", "cd": "",
    "ud": "", "sd": "", "rc": "", "ac": "", "as": "", "us": "", "ssc": "", "sv": "", "vfb": "", "vfl": "", "tsg": "",
    "fk": "", "sk": "", "if": "", "bk": "", "ik": "", "club": "", "de": "", "calcio": "", "1.": "", "fsv": "", "rcd": "",
}
JUNK = re.compile(r"\b(women|ladies|wfc|w\.f\.c|femen|frauen|feminin|u-?\d\d|under-\d\d|reserves?|youth|academy|ii|b team|futsal)\b", re.I)


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9' .&-]", " ", s).replace("-", " ").replace("&", " and ")
    toks = []
    for t in s.split():
        t = ABBREV.get(t, t)
        toks.extend(t.split())
    return " ".join(toks)


def score(fd: str, cand: str) -> float:
    a, b = norm(fd), norm(cand)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = set(a.split()), set(b.split())
    jac = len(ta & tb) / len(ta | tb)
    sub = 0.9 if (f" {a} " in f" {b} " or f" {b} " in f" {a} ") else 0.0
    return max(jac, sub * (0.8 + 0.2 * min(len(a), len(b)) / max(len(a), len(b))), difflib.SequenceMatcher(None, a, b).ratio() * 0.9)


def country_of(league: str) -> str | None:
    if league.startswith("X_"):
        return EXTRA_COUNTRY.get(league[2:])
    code = re.sub(r"\d", "", league)
    return LEAGUE_COUNTRY.get(code)


def match_stadiums(fd_teams: dict, clubs: dict) -> dict:
    out = {}
    for team, league in fd_teams.items():
        cc = country_of(league)
        best, best_s = None, 0.0
        for club in clubs.get(cc, []):
            names = [club["label"], *club["alts"]]
            if JUNK.search(club["label"]):
                continue
            s = max(score(team, n) for n in names)
            if s > best_s:
                best, best_s = club, s
        if best and best_s >= 0.72:
            out[team] = {"qid": best["qid"], "club": best["label"], "lat": best["lat"], "lon": best["lon"],
                         "elev": best["elev"], "country": cc, "match": round(best_s, 2)}
    return out


def haversine(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def add_stations(stadiums: dict, raw: Path) -> None:
    path = raw / "meteostat" / "stations_lite.json.gz"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(httpx.get("https://bulk.meteostat.net/v2/stations/lite.json.gz", headers=UA, timeout=120).content)
    stations = json.loads(gzip.decompress(path.read_bytes()))
    good = []
    for s in stations:
        loc = s.get("location") or {}
        inv = (s.get("inventory") or {}).get("daily") or {}
        if loc.get("latitude") is None or not inv.get("start") or (inv.get("end") or "") < "2016":
            continue
        good.append((loc["latitude"], loc["longitude"], loc.get("elevation"), s["id"], inv["start"], inv["end"]))
    for team, st in stadiums.items():
        best = min(good, key=lambda g: haversine(st["lat"], st["lon"], g[0], g[1]) + (30 if g[4] > "2011" else 0))
        dist = haversine(st["lat"], st["lon"], best[0], best[1])
        if dist <= 60:
            st["station"] = best[3]
            st["station_km"] = round(dist, 1)
            if st.get("elev") is None and best[2] is not None:
                st["elev"] = float(best[2])
                st["elev_from"] = "nearest weather station"


def fetch_weather(stadiums: dict, raw: Path) -> None:
    ids = sorted({s["station"] for s in stadiums.values() if s.get("station")})
    with httpx.Client(headers=UA, timeout=60) as client:
        for i, sid in enumerate(ids):
            path = raw / "meteostat" / "daily" / f"{sid}.csv.gz"
            if path.exists() and time.time() - path.stat().st_mtime < 6 * 86400:
                continue
            for attempt in range(3):
                try:
                    r = client.get(f"https://bulk.meteostat.net/v2/daily/{sid}.csv.gz")
                    if r.status_code == 404:
                        break
                    r.raise_for_status()
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(r.content)
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(3)
            if i % 100 == 0:
                print(f"  weather {i}/{len(ids)}", flush=True)


def fetch_managers(stadiums: dict) -> dict:
    qids = sorted({s["qid"] for s in stadiums.values()})
    by_qid = defaultdict(list)
    for i in range(0, len(qids), 150):
        chunk = " ".join(f"wd:{q}" for q in qids[i:i + 150])
        query = f"""SELECT ?club ?coachLabel ?start ?end WHERE {{
          VALUES ?club {{ {chunk} }}
          ?club p:P286 ?st . ?st ps:P286 ?coach . OPTIONAL {{ ?st pq:P580 ?start }} OPTIONAL {{ ?st pq:P582 ?end }}
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }} }}"""
        for attempt in range(3):
            try:
                r = httpx.post("https://query.wikidata.org/sparql", data={"query": query},
                               headers={**UA, "Accept": "application/sparql-results+json"}, timeout=90)
                r.raise_for_status()
                for b in r.json()["results"]["bindings"]:
                    start = b.get("start", {}).get("value", "")[:10]
                    if start:
                        by_qid[b["club"]["value"].rsplit("/", 1)[1]].append(
                            [start, b.get("end", {}).get("value", "")[:10] or None, b["coachLabel"]["value"]])
                break
            except Exception as exc:  # noqa: BLE001
                print("  managers retry", exc)
                time.sleep(8)
        time.sleep(1)
    out = {}
    for team, st in stadiums.items():
        rows = sorted(by_qid.get(st["qid"], []), key=lambda r: (r[0], r[1] or ""))
        if rows:
            out[team] = rows
    return out


def match_espn(fd_games: list[dict], espn_rows: list[dict]) -> dict:
    """Vote fd team -> ESPN team id from fixtures on the same date with similar names."""
    by_day = defaultdict(list)
    for e in espn_rows:
        by_day[(e.get("start") or "")[:10]].append(e)
    votes = defaultdict(Counter)
    for g in fd_games:
        day = g["date"].isoformat()
        best, best_s = None, 0.0
        for e in by_day.get(day, []):
            if str(e.get("hs")) != str(int(g["hs"])) or str(e.get("as")) != str(int(g["as"])):
                continue
            s = score(g["home"], e["home"] or "") + score(g["away"], e["away"] or "")
            if s > best_s:
                best, best_s = e, s
        if best and best_s >= 1.3:
            votes[g["home"]][best["hid"]] += 1
            votes[g["away"]][best["aid"]] += 1
    return {team: c.most_common(1)[0][0] for team, c in votes.items() if c.most_common(1)[0][1] >= 3}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/workspace/rdk-train-data")
    ap.add_argument("--skip-weather", action="store_true")
    args = ap.parse_args()
    raw = Path(args.data_dir)
    sys.path.insert(0, str(ROOT / "scripts"))
    sys.path.insert(0, str(ROOT))
    import train_models as T  # noqa: E402
    from fetch_espn_soccer import load_all  # noqa: E402

    OUT.mkdir(parents=True, exist_ok=True)
    games, _ = T.football_games(raw)
    leagues = defaultdict(Counter)
    for g in games:
        leagues[g["home"]][g["league"]] += 1
        leagues[g["away"]][g["league"]] += 1
    fd_teams = {t: c.most_common(1)[0][0] for t, c in leagues.items()}
    clubs_path = raw / "wikidata" / "clubs.json"
    clubs = json.loads(clubs_path.read_text())
    stadiums = match_stadiums(fd_teams, clubs)
    print(flush=True)
    print(f"stadiums matched {len(stadiums)}/{len(fd_teams)}")
    add_stations(stadiums, raw)
    print(f"with weather station {sum(1 for s in stadiums.values() if s.get('station'))}")
    (OUT / "stadiums.json").write_text(json.dumps(stadiums, indent=0, sort_keys=True))
    if not args.skip_weather:
        fetch_weather(stadiums, raw)
    mpath = OUT / "managers.json"
    managers = json.loads(mpath.read_text()) if args.skip_weather and mpath.exists() else fetch_managers(stadiums)
    print(f"managers for {len(managers)} teams")
    (OUT / "managers.json").write_text(json.dumps(managers, indent=0, sort_keys=True))
    espn = load_all(raw)
    names = match_espn(games, espn)
    print(f"espn ids for {len(names)} teams")
    (OUT / "espn_names.json").write_text(json.dumps(names, indent=0, sort_keys=True))


if __name__ == "__main__":
    main()
