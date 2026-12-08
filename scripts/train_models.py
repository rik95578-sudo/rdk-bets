"""Rebuild every RDK AI model from free, no-login data. Runs offline (not on Render).

    python scripts/train_models.py [--data-dir /path/to/raw]

Downloads results since 2010, replays them through app.rdk_ai.features to build
walk-forward features, trains calibrated HistGradientBoosting models with a
time-based split (test = the latest season), then refits on everything and
writes compact models to app/rdk_ai/models plus data/rdk_ai_stats.json.

Sources (all free, no key, no login):
  football  football-data.co.uk main leagues 2010/11-now (results, shots, odds)
            and its extra-league files (new/*.csv; results and closing odds)
  tennis    Jeff Sackmann ATP/WTA match files (GitHub archive) + tennismylife ATP
  NBA, NHL  sportsdataverse schedule releases on GitHub
  NFL       nflverse games.csv (scores and closing moneylines)
  MLB       Retrosheet game logs
Boxing is skipped: the only full fight-record databases need a login or forbid scraping.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import math
import sys
import time
import zipfile
import zlib
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import httpx
import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.rdk_ai.features import FOOTBALL_FEATURES, GENERIC_FEATURES, TeamState  # noqa: E402

MODEL_DIR = ROOT / "app" / "rdk_ai" / "models"
STATS = ROOT / "data" / "rdk_ai_stats.json"
UA = {"User-Agent": "RDK-BETS-trainer/1.0 (research; no API key)"}

FD_SEASONS = [f"{y % 100:02d}{(y + 1) % 100:02d}" for y in range(2010, 2027)]
FD_EXTRA = ["ARG", "AUT", "BRA", "CHN", "DNK", "FIN", "IRL", "JPN", "MEX", "NOR", "POL", "ROU", "RUS", "SWE", "SWZ", "USA"]


# ---------------------------------------------------------------- download

def fetch(url: str, dest: Path, *, max_age_days: float = 3.0) -> bytes | None:
    if dest.exists() and dest.stat().st_size > 0 and (time.time() - dest.stat().st_mtime) < max_age_days * 86400:
        return dest.read_bytes()
    for attempt in range(3):
        try:
            response = httpx.get(url, headers=UA, timeout=60, follow_redirects=True)
            if response.status_code == 404:
                return None
            response.raise_for_status()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(response.content)
            return response.content
        except Exception as exc:  # noqa: BLE001
            print(f"  retry {attempt + 1} {url}: {exc}")
            time.sleep(2 + attempt * 3)
    return dest.read_bytes() if dest.exists() else None


def _d(value: str) -> date | None:
    value = (value or "").strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(value[:10] if fmt == "%Y-%m-%d" else value, fmt).date()
        except ValueError:
            continue
    return None


def _f(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _odds3(row: dict, groups) -> tuple | None:
    for h, d, a in groups:
        trio = (_f(row.get(h)), _f(row.get(d)), _f(row.get(a)))
        if all(x and x > 1.0 for x in trio):
            return trio
    return None


# Features use PRE-MATCH prices (what the live app sees days before kick-off).
# Closing prices are kept separately, only to measure closing line value.
ODDS_1X2 = [("AvgH", "AvgD", "AvgA"), ("BbAvH", "BbAvD", "BbAvA"), ("PSH", "PSD", "PSA"), ("B365H", "B365D", "B365A")]
CLOSE_1X2 = [("AvgCH", "AvgCD", "AvgCA"), ("PSCH", "PSCD", "PSCA"), ("B365CH", "B365CD", "B365CA")]
ODDS_OU = [("Avg>2.5", "Avg<2.5"), ("BbAv>2.5", "BbAv<2.5"), ("B365>2.5", "B365<2.5")]


def _odds2(row: dict, groups) -> tuple | None:
    for o, u in groups:
        pair = (_f(row.get(o)), _f(row.get(u)))
        if all(x and x > 1.0 for x in pair):
            return pair
    return None


def football_games(raw_dir: Path) -> tuple[list[dict], dict]:
    games, leagues = [], set()
    for season in FD_SEASONS:
        blob = fetch(f"https://www.football-data.co.uk/mmz4281/{season}/data.zip", raw_dir / "football" / f"{season}.zip",
                     max_age_days=1 if season >= "2526" else 60)
        if not blob:
            continue
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            for name in archive.namelist():
                if not name.lower().endswith(".csv"):
                    continue
                code = name.rsplit("/", 1)[-1].split(".")[0].upper()
                text = archive.read(name).decode("utf-8-sig", "replace")
                for row in csv.DictReader(io.StringIO(text)):
                    when = _d(row.get("Date", ""))
                    hg, ag = _f(row.get("FTHG")), _f(row.get("FTAG"))
                    home, away = (row.get("HomeTeam") or "").strip(), (row.get("AwayTeam") or "").strip()
                    if when is None or hg is None or ag is None or not home or not away:
                        continue
                    leagues.add(code)
                    games.append({"date": when, "league": code, "home": home, "away": away, "hs": hg, "as": ag,
                                  "hst": _f(row.get("HST")), "ast": _f(row.get("AST")),
                                  "odds": _odds3(row, ODDS_1X2), "ou": _odds2(row, ODDS_OU),
                                  "close": _odds3(row, CLOSE_1X2), "max": _odds3(row, [("MaxH", "MaxD", "MaxA"), ("BbMxH", "BbMxD", "BbMxA")])})
    for code in FD_EXTRA:
        blob = fetch(f"https://www.football-data.co.uk/new/{code}.csv", raw_dir / "football" / f"new_{code}.csv", max_age_days=3)
        if not blob:
            continue
        for row in csv.DictReader(io.StringIO(blob.decode("utf-8-sig", "replace"))):
            when = _d(row.get("Date", ""))
            hg, ag = _f(row.get("HG")), _f(row.get("AG"))
            if when is None or when.year < 2010 or hg is None or ag is None:
                continue
            league = f"X_{code}"
            leagues.add(league)
            games.append({"date": when, "league": league, "home": row.get("Home", "").strip(), "away": row.get("Away", "").strip(),
                          "hs": hg, "as": ag, "hst": None, "ast": None,
                          # Extra-league files only carry closing prices; use none as features
                          # (to avoid training on information unavailable before kick-off).
                          "odds": None, "ou": None,
                          "close": _odds3(row, [("AvgCH", "AvgCD", "AvgCA"), ("PSCH", "PSCD", "PSCA"), ("B365CH", "B365CD", "B365CA")]),
                          "max": _odds3(row, [("MaxCH", "MaxCD", "MaxCA")])})
    games.sort(key=lambda g: g["date"])
    return games, {"leagues": len(leagues), "matches": len(games), "first": games[0]["date"].isoformat(), "last": games[-1]["date"].isoformat()}


def nba_games(raw_dir: Path) -> list[dict]:
    out = {}
    for year in range(2010, 2028):
        blob = fetch("https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
                     f"nba_stats_schedules/nba_schedule_{year}.csv.gz", raw_dir / "nba" / f"{year}.csv.gz",
                     max_age_days=1 if year >= 2026 else 90)
        if not blob:
            continue
        for row in csv.DictReader(io.StringIO(gzip.decompress(blob).decode("utf-8", "replace"))):
            hs, as_ = _f(row.get("home_pts")), _f(row.get("away_pts"))
            when = _d(row.get("game_date", "")[:10])
            if hs is None or as_ is None or when is None or (hs == 0 and as_ == 0):
                continue
            out[row.get("game_id") or f"{when}{row.get('home_team_name')}"] = {
                "date": when, "home": row.get("home_team_name", ""), "away": row.get("away_team_name", ""), "hs": hs, "as": as_}
    return sorted(out.values(), key=lambda g: g["date"])


def nhl_games(raw_dir: Path) -> list[dict]:
    out = {}
    for year in range(2010, 2028):
        blob = fetch("https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
                     f"nhl_schedules/nhl_schedule_{year}.csv", raw_dir / "nhl" / f"{year}.csv",
                     max_age_days=1 if year >= 2026 else 90)
        if not blob:
            continue
        for row in csv.DictReader(io.StringIO(blob.decode("utf-8", "replace"))):
            if row.get("game_type") not in {"R", "P", "2", "3"}:
                continue
            hs, as_ = _f(row.get("home_score")), _f(row.get("away_score"))
            when = _d(row.get("game_date", "")[:10])
            if hs is None or as_ is None or when is None:
                continue
            out[row.get("game_id") or f"{when}{row.get('home_team_abbr')}"] = {
                "date": when, "home": row.get("home_team_abbr", ""), "away": row.get("away_team_abbr", ""), "hs": hs, "as": as_}
    return sorted(out.values(), key=lambda g: g["date"])


def nfl_games(raw_dir: Path) -> list[dict]:
    blob = fetch("https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv", raw_dir / "nfl" / "games.csv", max_age_days=1)
    out = []
    for row in csv.DictReader(io.StringIO((blob or b"").decode("utf-8", "replace"))):
        season = int(row.get("season") or 0)
        hs, as_ = _f(row.get("home_score")), _f(row.get("away_score"))
        when = _d(row.get("gameday", ""))
        if season < 2010 or hs is None or as_ is None or when is None:
            continue
        hml, aml = _f(row.get("home_moneyline")), _f(row.get("away_moneyline"))
        odds = None
        if hml and aml:
            dec = lambda ml: 1 + (ml / 100 if ml > 0 else 100 / -ml)  # noqa: E731
            odds = (dec(hml), dec(aml))
        out.append({"date": when, "home": row["home_team"], "away": row["away_team"], "hs": hs, "as": as_,
                    "neutral": (row.get("location") or "").lower() == "neutral", "odds": odds})
    return sorted(out, key=lambda g: g["date"])


def mlb_games(raw_dir: Path) -> list[dict]:
    out = []
    for year in range(2010, 2027):
        blob = fetch(f"https://www.retrosheet.org/gamelogs/gl{year}.zip", raw_dir / "mlb" / f"gl{year}.zip", max_age_days=30)
        if not blob:
            continue
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            for name in archive.namelist():
                for row in csv.reader(io.StringIO(archive.read(name).decode("latin-1"))):
                    if len(row) < 11:
                        continue
                    when = _d(row[0])
                    vs, hs = _f(row[9]), _f(row[10])
                    if when is None or vs is None or hs is None:
                        continue
                    out.append({"date": when, "home": row[6], "away": row[3], "hs": hs, "as": vs})
    return sorted(out, key=lambda g: g["date"])


ROUND_ORDER = {"Q1": 0, "Q2": 1, "Q3": 2, "R128": 3, "R64": 4, "R32": 5, "R16": 6, "RR": 6, "QF": 7, "SF": 8, "BR": 9, "F": 10}


def tennis_games(raw_dir: Path) -> list[dict]:
    out = []
    for tour in ("atp", "wta"):
        for year in range(2010, 2027):
            blob = fetch(f"https://raw.githubusercontent.com/Aneeshers/tennis-sackmann-archive/master/{tour}/{tour}_matches_{year}.csv",
                         raw_dir / "tennis" / f"{tour}_{year}.csv", max_age_days=7 if year >= 2025 else 120)
            if not blob and tour == "atp":
                blob = fetch(f"https://stats.tennismylife.org/data/{year}.csv", raw_dir / "tennis" / f"tml_{year}.csv", max_age_days=3)
            if not blob:
                continue
            for row in csv.DictReader(io.StringIO(blob.decode("utf-8", "replace"))):
                when = _d(row.get("tourney_date", ""))
                w, l = (row.get("winner_name") or "").strip(), (row.get("loser_name") or "").strip()
                if when is None or not w or not l:
                    continue
                rnd = ROUND_ORDER.get((row.get("round") or "").strip(), 5)
                order = (row.get("tourney_id") or "", rnd, int(_f(row.get("match_num")) or 0))
                # Random-but-deterministic orientation so "home" is not always the winner.
                if zlib.crc32(f"{w}|{l}|{when}".encode()) % 2:
                    out.append({"date": when, "home": f"{tour}:{w}", "away": f"{tour}:{l}", "hs": 1.0, "as": 0.0, "neutral": True, "order": order})
                else:
                    out.append({"date": when, "home": f"{tour}:{l}", "away": f"{tour}:{w}", "hs": 0.0, "as": 1.0, "neutral": True, "order": order})
    # Every match of a tournament shares tourney_date, and archive files are not
    # always in round order. Sorting by round stops later rounds leaking into
    # the features of earlier ones.
    return sorted(out, key=lambda g: (g["date"], g["order"]))


# ---------------------------------------------------------------- features + training

def replay(sport: str, games: list[dict]):
    state = TeamState(sport)
    X, rows = [], []
    for g in games:
        neutral = bool(g.get("neutral"))
        if sport == "football":
            X.append(state.features(g["home"], g["away"], g["date"], odds=g.get("odds"), over_odds=g.get("ou"), league=g["league"]))
            state.update(g["home"], g["away"], g["date"], g["hs"], g["as"], hst=g.get("hst"), ast=g.get("ast"), league=g["league"])
        else:
            X.append(state.features(g["home"], g["away"], g["date"], neutral=neutral, odds=g.get("odds")))
            state.update(g["home"], g["away"], g["date"], g["hs"], g["as"], neutral=neutral)
        rows.append(g)
    return np.array(X, dtype=np.float64), rows


def make_model(classes: int):
    base = HistGradientBoostingClassifier(
        max_iter=250, learning_rate=0.05, max_leaf_nodes=24, min_samples_leaf=80,
        l2_regularization=1.0, early_stopping=True, validation_fraction=0.1, random_state=7,
    )
    return CalibratedClassifierCV(base, method="isotonic", cv=3)


def metrics(prob: np.ndarray, y: np.ndarray) -> dict:
    prob = np.clip(prob, 1e-6, 1 - 1e-6)
    if prob.ndim == 1:
        p2 = np.stack([1 - prob, prob], axis=1)
    else:
        p2 = prob / prob.sum(axis=1, keepdims=True)
    ll = float(-np.mean(np.log(p2[np.arange(len(y)), y])))
    acc = float(np.mean(p2.argmax(axis=1) == y))
    top = p2.max(axis=1)
    mask = top >= 0.70
    hit = float(np.mean(p2.argmax(axis=1)[mask] == y[mask])) if mask.any() else None
    # Calibration: expected calibration error over 10 bins of the top pick.
    bins = np.clip((top * 10).astype(int), 0, 9)
    ece = 0.0
    for b in range(10):
        sel = bins == b
        if sel.any():
            ece += sel.mean() * abs(np.mean(p2.argmax(axis=1)[sel] == y[sel]) - top[sel].mean())
    return {"n": int(len(y)), "accuracy": round(acc, 4), "log_loss": round(ll, 4),
            "picks_70": int(mask.sum()), "hit_rate_70": None if hit is None else round(hit, 4), "ece": round(float(ece), 4)}


def binary_hit(prob: np.ndarray, y: np.ndarray, threshold: float = 0.70) -> dict:
    """Hit rate when either side of a yes/no market is at least the threshold."""
    yes = prob >= threshold
    no = (1 - prob) >= threshold
    hits = int(np.sum(y[yes] == 1) + np.sum(y[no] == 0))
    n = int(yes.sum() + no.sum())
    return {"picks": n, "hits": hits, "hit_rate": round(hits / n, 4) if n else None}


def train_sport(sport: str, games: list[dict], test_from: date, warmup_until: date) -> tuple[dict, dict]:
    X, rows = replay(sport, games)
    dates = np.array([r["date"] for r in rows])
    keep = dates >= warmup_until
    X, rows, dates = X[keep], [r for r, k in zip(rows, keep) if k], dates[keep]
    y = np.array([0 if r["hs"] > r["as"] else 1 for r in rows])  # 0 = home wins
    if sport == "tennis":
        y = np.array([0 if r["hs"] > r["as"] else 1 for r in rows])
    train, test = dates < test_from, dates >= test_from
    model = make_model(2).fit(X[train], y[train])
    p_home = model.predict_proba(X[test])[:, 0]
    elo_home = 1.0 / (1.0 + 10 ** (-X[test][:, 0] / 400.0))
    report = {
        "train_n": int(train.sum()), "test_n": int(test.sum()), "test_from": test_from.isoformat(),
        "rdk_ai": metrics(np.stack([p_home, 1 - p_home], axis=1), y[test]),
        "elo_baseline": metrics(np.stack([elo_home, 1 - elo_home], axis=1), y[test]),
    }
    final = make_model(2).fit(X, y)
    return report, {"model": final, "features": GENERIC_FEATURES, "sport": sport, "trained_through": rows[-1]["date"].isoformat(), "n": int(len(y))}


def train_football(games: list[dict], test_from: date, warmup_until: date) -> tuple[dict, dict]:
    X, rows = replay("football", games)
    dates = np.array([r["date"] for r in rows])
    keep = dates >= warmup_until
    X, rows, dates = X[keep], [r for r, k in zip(rows, keep) if k], dates[keep]
    hs = np.array([r["hs"] for r in rows]); as_ = np.array([r["as"] for r in rows])
    y1x2 = np.where(hs > as_, 0, np.where(hs == as_, 1, 2))
    y_o25 = (hs + as_ > 2.5).astype(int)
    y_o15 = (hs + as_ > 1.5).astype(int)
    y_btts = ((hs > 0) & (as_ > 0)).astype(int)
    train, test = dates < test_from, dates >= test_from
    # Rows without odds at all are kept: the trees learn a no-odds branch, which
    # the live app needs for fixtures that have no price yet.
    report = {"train_n": int(train.sum()), "test_n": int(test.sum()), "test_from": test_from.isoformat()}
    models = {}
    rng = np.random.default_rng(11)

    def augmented(Xa, ya):
        # Copy a fifth of the rows with prices removed so the trees learn a
        # sensible no-odds branch (Europe fixtures and fresh fixtures lack prices).
        pick = rng.random(len(ya)) < 0.2
        extra = Xa[pick].copy()
        extra[:, 16:20] = np.nan
        return np.vstack([Xa, extra]), np.concatenate([ya, ya[pick]])

    for key, y, classes in (("result", y1x2, 3), ("over25", y_o25, 2), ("over15", y_o15, 2), ("btts", y_btts, 2)):
        m = make_model(classes).fit(*augmented(X[train], y[train]))
        prob = m.predict_proba(X[test])
        if classes == 3:
            report[key] = metrics(prob, y[test])
            imp = X[test][:, 16:19]
            has = ~np.isnan(imp).any(axis=1)
            report["market_baseline_result"] = metrics(imp[has], y[test][has])
            report["rdk_ai_result_on_priced"] = metrics(prob[has], y[test][has])
            dc = np.clip(np.stack([prob[:, 0] + prob[:, 1], prob[:, 1] + prob[:, 2], prob[:, 0] + prob[:, 2]], axis=1), 0, 1)
            yt = y[test]
            dc_hits = {"1X": yt != 2, "X2": yt != 0, "12": yt != 1}
            picks = hits = 0
            for j, name in enumerate(("1X", "X2", "12")):
                sel = dc[:, j] >= 0.70
                picks += int(sel.sum()); hits += int(dc_hits[name][sel].sum())
            report["double_chance_70"] = {"picks": picks, "hits": hits, "hit_rate": round(hits / picks, 4) if picks else None}
            # Betting reality check for 70%+ result picks: ROI at pre-match average
            # prices, and closing line value (pre-match price / closing price - 1).
            test_rows = [r for r, t in zip(rows, test) if t]
            top = prob.argmax(axis=1); sure = prob.max(axis=1) >= 0.70
            profit = staked = 0.0; clv = []; best_profit = 0.0; value_n = value_profit = 0
            for i in np.where(sure)[0]:
                r = test_rows[i]
                if not r.get("odds"):
                    continue
                price = r["odds"][top[i]]
                staked += 1
                won = top[i] == yt[i]
                profit += (price - 1) if won else -1
                if r.get("max"):
                    best_profit += (r["max"][top[i]] - 1) if won else -1
                if r.get("close"):
                    clv.append(price / r["close"][top[i]] - 1)
            report["result_70_betting"] = {
                "bets": int(staked), "roi_avg_odds": round(profit / staked, 4) if staked else None,
                "roi_best_odds": round(best_profit / staked, 4) if staked else None,
                "mean_clv": round(float(np.mean(clv)), 4) if clv else None, "clv_n": len(clv),
            }
            # Value bets: model probability x best price - 1 >= 5%, any probability.
            for i in range(len(test_rows)):
                r = test_rows[i]
                if not r.get("max"):
                    continue
                for j in range(3):
                    edge = prob[i, j] * r["max"][j] - 1
                    if edge >= 0.05:
                        value_n += 1
                        value_profit += (r["max"][j] - 1) if j == yt[i] else -1
            report["value_5pct_best_odds"] = {"bets": value_n, "roi": round(value_profit / value_n, 4) if value_n else None}
        else:
            p = prob[:, 1]
            report[key] = {**metrics(np.stack([1 - p, p], axis=1), y[test]), "either_side_70": binary_hit(p, y[test])}
        if key == "result":
            noodds = X[test].copy(); noodds[:, 16:20] = np.nan
            report["result_without_odds"] = metrics(m.predict_proba(noodds), y[test])
        final = make_model(classes).fit(*augmented(X, y))
        models[key] = final
    # Per-league hit rate at 70% for the result market on the test season.
    return report, {"models": models, "features": FOOTBALL_FEATURES, "trained_through": rows[-1]["date"].isoformat(), "n": int(len(rows))}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="/workspace/rdk-train-data")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    raw = Path(args.data_dir)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    stats = json.loads(STATS.read_text()) if STATS.exists() else {}
    stats.setdefault("sports", {})
    only = set(filter(None, args.only.split(",")))

    plan = [
        ("football", None, date(2025, 7, 1), date(2011, 1, 1)),
        ("basketball", nba_games, date(2025, 10, 1), date(2011, 1, 1)),
        ("american_football", nfl_games, date(2025, 8, 1), date(2011, 1, 1)),
        ("ice_hockey", nhl_games, date(2025, 9, 1), date(2011, 1, 1)),
        ("baseball", mlb_games, date(2025, 3, 1), date(2011, 1, 1)),
        ("tennis", tennis_games, date(2025, 1, 1), date(2011, 1, 1)),
    ]
    for sport, loader, test_from, warmup in plan:
        if only and sport not in only:
            continue
        print(f"== {sport}")
        if sport == "football":
            games, info = football_games(raw)
            report, bundle = train_football(games, test_from, warmup)
        else:
            games = loader(raw)
            if len(games) < 2000:
                print(f"  skipped: only {len(games)} games")
                stats["sports"][sport] = {"skipped": f"only {len(games)} games downloaded"}
                continue
            info = {"matches": len(games), "first": games[0]["date"].isoformat(), "last": games[-1]["date"].isoformat()}
            report, bundle = train_sport(sport, games, test_from, warmup)
        joblib.dump(bundle, MODEL_DIR / f"{sport}.joblib", compress=3)
        stats["sports"][sport] = {"data": info, "report": report,
                                  "model_kb": round((MODEL_DIR / f"{sport}.joblib").stat().st_size / 1024)}
        print(json.dumps(stats["sports"][sport], indent=1, default=str)[:3000])
    stats["generated"] = datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    stats["total_matches"] = sum(s.get("data", {}).get("matches", 0) for s in stats["sports"].values())
    stats["boxing"] = "Not trained: full fight-record databases (BoxRec) need a login and forbid scraping."
    STATS.write_text(json.dumps(stats, indent=1, default=str))
    print("total matches", stats["total_matches"])


if __name__ == "__main__":
    main()
