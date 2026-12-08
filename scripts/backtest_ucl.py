"""Score ClubElo-to-goals on last season's Champions League matches.

The goal conversion is fixed in app.data.clubelo.elo_to_lambdas. Nothing here
is adjusted after seeing these results. A match is kept only when both clubs
have a ClubElo history point strictly before the kickoff.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import numpy as np

from app.data.clubelo import ClubElo, elo_on, elo_to_lambdas
from app.data.espn import event_state, iter_competitions, scoreboard, side_name, side_score
from app.models.goals import goal_matrix, outcome_probs
from app.models.metrics import accuracy, brier, log_loss


def _days(start: date, end: date) -> list[date]:
    found = []
    cursor = start
    while cursor <= end:
        # Tuesday and Wednesday are the usual matchdays. Saturdays catch the final.
        if cursor.weekday() in {1, 2} or (cursor.month >= 5 and cursor.weekday() == 5):
            found.append(cursor)
        cursor += timedelta(days=1)
    return found


def collect(start: date, end: date) -> list[dict]:
    rows = []
    seen: set[tuple] = set()
    for day in _days(start, end):
        payload = scoreboard("soccer", "uefa.champions", day.strftime("%Y%m%d"), max_age_hours=24 * 60)
        if not payload:
            continue
        for event, comp in iter_competitions(payload):
            if event_state(comp, event) != "post":
                continue
            played = ((comp.get("date") or event.get("date") or "")[:10])
            if played != day.isoformat():
                continue
            home = away = None
            hs = as_ = None
            for side in comp.get("competitors") or []:
                if side.get("homeAway") == "home":
                    home, hs = side_name(side), side_score(side)
                elif side.get("homeAway") == "away":
                    away, as_ = side_name(side), side_score(side)
            if not home or not away or hs is None or as_ is None:
                continue
            ident = (played, home, away)
            if ident in seen:
                continue
            seen.add(ident)
            if hs > as_:
                outcome = 0
            elif hs == as_:
                outcome = 1
            else:
                outcome = 2
            rows.append({"date": played, "home": home, "away": away, "hg": int(hs), "ag": int(as_), "outcome": outcome})
    return rows


def main() -> None:
    # 2024/25 is the last completed Champions League season.
    start, end = date(2024, 9, 1), date(2025, 6, 1)
    matches = collect(start, end)
    table = ClubElo()
    table.load()
    if not table.available:
        raise SystemExit(f"ClubElo unavailable: {table.error}")
    histories: dict[str, list] = {}
    probs = []
    outcomes = []
    skipped = 0
    for match in matches:
        home = table.match(match["home"])
        away = table.match(match["away"])
        if home is None or away is None:
            skipped += 1
            continue
        for club in (home, away):
            if club.slug not in histories:
                histories[club.slug] = table.history(club)
        played = date.fromisoformat(match["date"])
        elo_home = elo_on(histories[home.slug], played)
        elo_away = elo_on(histories[away.slug], played)
        if elo_home is None or elo_away is None:
            skipped += 1
            continue
        lam_h, lam_a = elo_to_lambdas(elo_home, elo_away)
        matrix = goal_matrix(lam_h, lam_a, -0.1)
        probs.append(outcome_probs(matrix))
        outcomes.append(match["outcome"])
    if not probs:
        raise SystemExit(f"no scored matches (collected {len(matches)}, skipped {skipped})")
    grid = np.array(probs, dtype=float)
    y = np.array(outcomes, dtype=int)
    home_rate = float(np.mean(y == 0))
    draw_rate = float(np.mean(y == 1))
    away_rate = float(np.mean(y == 2))
    constant = np.tile([home_rate, draw_rate, away_rate], (len(y), 1))
    report = {
        "competition": "UEFA Champions League",
        "season": "2024/25",
        "from": start.isoformat(),
        "to": end.isoformat(),
        "matches_found": len(matches),
        "matches_scored": int(len(y)),
        "skipped_without_elo": skipped,
        "model": "ClubElo gap to expected goals (1.45/1.15 at equality, 100-point home edge), Dixon-Coles rho -0.1",
        "log_loss": round(log_loss(grid, y), 4),
        "brier": round(brier(grid, y), 4),
        "accuracy": round(accuracy(grid, y), 4),
        "climatology_log_loss": round(log_loss(constant, y), 4),
        "climatology_accuracy": round(accuracy(constant, y), 4),
        "home_win_rate": round(home_rate, 4),
        "note": "Parameters were set before this run and were not changed after seeing the scores. Climatology uses this sample's own outcome rates, so its log loss is the in-sample constant baseline, not a forecast.",
    }
    print(json.dumps(report, indent=2))
    path = "data/ucl_backtest.json"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
