"""Held-out evaluation. Writes data/backtest_results.json.

Football is a single pre-season fit (before 1 Aug 2025) scored on the 2025/26
season. Elo sports are walk-forward: each holdout game is predicted, then the
rating is updated. Nothing here is tuned on the holdout.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import zipfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import numpy as np

from app.models.elo import EloTable
from app.models.goals import blend_market, fit_goals, goal_matrix, outcome_probs, top_scorelines
from app.models.metrics import accuracy, brier, devig, log_loss
from app.sports.football import LEAGUES, SEASONS, _decode, _odds, _parse_date
from app.sports.points_sports import NFL_NAMES
from app.store import cache_path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "backtest_results.json"
FOOTBALL_CUTOFF = date(2025, 8, 1)
FOOTBALL_END = date(2026, 6, 15)
MAJOR = ["E0", "E1", "D1", "SP1", "I1", "F1", "N1", "P1"]


def _read_football():
    rows = []
    for season in SEASONS:
        path = cache_path("football", f"{season}.zip")
        if not path.exists():
            continue
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if not name.lower().endswith(".csv"):
                    continue
                code = name.rsplit("/", 1)[-1].split(".")[0].upper()
                text = _decode(archive.read(name))
                for row in csv.DictReader(io.StringIO(text)):
                    played = _parse_date(row.get("Date", ""))
                    if played is None or not row.get("FTHG"):
                        continue
                    try:
                        hg, ag = int(row["FTHG"]), int(row["FTAG"])
                    except ValueError:
                        continue
                    rows.append({
                        "date": played, "competition": code,
                        "home": row["HomeTeam"], "away": row["AwayTeam"],
                        "hg": hg, "ag": ag, "odds": _odds(row),
                    })
    return rows


def _outcome(hg: int, ag: int) -> int:
    if hg > ag:
        return 0
    if hg == ag:
        return 1
    return 2


def football_report(rows: list[dict]) -> dict:
    by_comp = defaultdict(list)
    for row in rows:
        if row["competition"] in MAJOR:
            by_comp[row["competition"]].append(row)
    model_rows, model_y = [], []
    blend_rows, blend_y = [], []
    market_rows, market_y = [], []
    top1 = top5 = scored = 0
    per_league = {}
    for code, matches in by_comp.items():
        matches.sort(key=lambda item: item["date"])
        train = [m for m in matches if m["date"] < FOOTBALL_CUTOFF]
        test = [m for m in matches if FOOTBALL_CUTOFF <= m["date"] < FOOTBALL_END]
        if len(train) < 200 or len(test) < 40:
            continue
        model = fit_goals([(m["date"], m["home"], m["away"], m["hg"], m["ag"]) for m in train], joint_mle=True)
        league_probs, league_y = [], []
        hits1 = hits5 = 0
        for match in test:
            if not model.known(match["home"]) or not model.known(match["away"]):
                continue
            lam_h, lam_a = model.lambdas(match["home"], match["away"])
            matrix = goal_matrix(lam_h, lam_a, model.rho)
            probs = outcome_probs(matrix)
            y = _outcome(match["hg"], match["ag"])
            model_rows.append(probs)
            model_y.append(y)
            league_probs.append(probs)
            league_y.append(y)
            top = top_scorelines(matrix, 5)
            scored += 1
            if (match["hg"], match["ag"]) == (top[0][0], top[0][1]):
                top1 += 1
                hits1 += 1
            if any((match["hg"], match["ag"]) == (h, a) for h, a, _p in top):
                top5 += 1
                hits5 += 1
            if match["odds"]:
                market = devig(list(match["odds"]))
                blended = outcome_probs(blend_market(matrix, tuple(market), 0.5))
                blend_rows.append(blended)
                blend_y.append(y)
                market_rows.append(market)
                market_y.append(y)
        if league_y:
            per_league[code] = {
                "name": LEAGUES.get(code, code),
                "n": len(league_y),
                "log_loss": round(log_loss(np.array(league_probs), np.array(league_y)), 4),
                "accuracy": round(accuracy(np.array(league_probs), np.array(league_y)), 4),
                "exact_top1": round(hits1 / len(league_y), 4),
                "exact_top5": round(hits5 / len(league_y), 4),
            }
    def pack(probs, outcomes):
        if not outcomes:
            return None
        arr = np.array(probs)
        y = np.array(outcomes)
        return {
            "n": int(len(y)),
            "log_loss": round(log_loss(arr, y), 4),
            "brier": round(brier(arr, y), 4),
            "accuracy": round(accuracy(arr, y), 4),
        }
    return {
        "protocol": "Fit on matches before 2025-08-01. Score 2025-08-01 to 2026-06-15. Market prices are the file's pre-closing average (Avg*) or Bet365, de-vigged. Blend weight 0.5 was chosen in advance.",
        "model": pack(model_rows, model_y),
        "market": pack(market_rows, market_y),
        "blend": pack(blend_rows, blend_y),
        "exact_score_top1": round(top1 / scored, 4) if scored else None,
        "exact_score_top5": round(top5 / scored, 4) if scored else None,
        "exact_score_n": scored,
        "leagues": per_league,
    }


def _walk_elo(games, *, k, home_adv, holdout_from: str):
    table = EloTable(k=k, home_adv=home_adv, use_mov=True)
    probs, outcomes = [], []
    for game in games:
        if game["date"] >= holdout_from and game["hs"] is not None:
            p = table.expect(game["home"], game["away"], neutral=game.get("neutral", False))
            probs.append([p, 1 - p])
            outcomes.append(0 if game["hs"] > game["as"] else 1)
        if game["hs"] is not None:
            table.update(game["home"], game["away"], game["hs"], game["as"], neutral=game.get("neutral", False))
    if not outcomes:
        return None
    arr, y = np.array(probs), np.array(outcomes)
    return {"n": int(len(y)), "log_loss": round(log_loss(arr, y), 4), "brier": round(brier(arr, y), 4), "accuracy": round(accuracy(arr, y), 4)}


def nba_report():
    games = []
    for year in range(2016, 2028):
        path = cache_path("nba", f"schedule_{year}.csv.gz")
        if not path.exists():
            continue
        text = gzip.decompress(path.read_bytes()).decode("utf-8", "replace")
        for row in csv.DictReader(io.StringIO(text)):
            if not row.get("home_pts") or not row.get("home_team_name"):
                continue
            games.append({
                "date": row["game_date"], "home": row["home_team_name"], "away": row["away_team_name"],
                "hs": float(row["home_pts"]), "as": float(row["away_pts"]), "neutral": False,
            })
    games.sort(key=lambda g: g["date"])
    return {
        "protocol": "Walk-forward Elo, K=20, home edge 60, margin-of-victory multiplier. Holdout is the 2025-26 season (from 2025-10-01 through 2026-06-30).",
        "result": _walk_elo(games, k=20, home_adv=60, holdout_from="2025-10-01"),
    }


def nfl_report():
    path = cache_path("nfl", "games.csv")
    games = []
    for row in csv.DictReader(io.StringIO(path.read_text())):
        if row.get("season", "0") < "2012" or not row.get("home_score"):
            continue
        if row.get("game_type") not in {"REG", "POST"}:
            continue
        games.append({
            "date": row["gameday"],
            "home": NFL_NAMES.get(row["home_team"], row["home_team"]),
            "away": NFL_NAMES.get(row["away_team"], row["away_team"]),
            "hs": float(row["home_score"]), "as": float(row["away_score"]),
            "neutral": (row.get("location") or "").lower() == "neutral",
        })
    games.sort(key=lambda g: g["date"])
    holdout = [g for g in games if g["date"] >= "2026-09-01"]
    return {
        "protocol": "Walk-forward Elo from 2012, K=20, home edge 48. Holdout is the 2026 NFL season.",
        "result": _walk_elo(games, k=20, home_adv=48, holdout_from="2026-09-01"),
        "holdout_games_available": len(holdout),
    }


def tennis_report():
    from app.sports.tennis import Tennis

    sport = Tennis()
    matches = []
    for year in range(2014, 2027):
        matches.extend(sport._read_tour("atp", year))
        matches.extend(sport._read_tour("wta", year))
    matches.sort(key=lambda m: m["date"])
    tables = {"atp": EloTable(k=26), "wta": EloTable(k=26)}
    probs, outcomes = [], []
    for match in matches:
        table = tables[match["tour"]]
        if match["date"] >= date(2026, 1, 1):
            p = table.expect(match["winner"], match["loser"])
            # expect() treats the first argument as the side we score. Winner is not known in advance.
            # Use a fixed order: alphabetical, so the label is not the result.
            a, b = sorted((match["winner"], match["loser"]))
            p_a = table.expect(a, b)
            probs.append([p_a, 1 - p_a])
            outcomes.append(0 if match["winner"] == a else 1)
        table.update(match["winner"], match["loser"], 1, 0)
    arr, y = np.array(probs), np.array(outcomes)
    return {
        "protocol": "Walk-forward overall Elo, K=26, no surface split in this score (the live model also blends surface). Holdout is 2026. Players are ordered alphabetically so the winner is not leaked into the row position.",
        "result": {"n": int(len(y)), "log_loss": round(log_loss(arr, y), 4), "brier": round(brier(arr, y), 4), "accuracy": round(accuracy(arr, y), 4)},
    }


def main() -> None:
    print("football…", flush=True)
    report = {
        "generated": datetime.utcnow().isoformat() + "Z",
        "football": football_report(_read_football()),
        "basketball": nba_report(),
        "american_football": nfl_report(),
        "tennis": tennis_report(),
        "boxing": {
            "result": None,
            "protocol": "Not backtested. Public records are current snapshots, not bout-by-bout histories, so a win-probability backtest would be invented.",
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
