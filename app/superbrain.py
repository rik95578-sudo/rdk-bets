"""Super Brain: learn after every graded game, trap detector, second opinion.

Learning is per league: finished games are appended to that league's
training rows (capped), the league's Dixon-Coles model is re-fit when there
are enough rows, and per-league diagnostics (rho, home advantage, goal
bias) are stored so a Teacher page can show them. Nothing here invents a
result — every row is a real finished game.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timezone

from app import storage

STATE_FILE = "superbrain_state.json"
MAX_ROWS_PER_LEAGUE = 5000
MIN_ROWS_TO_REFIT = 20


def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _parse_score(score: str) -> tuple[int, int] | None:
    try:
        h, a = (int(x) for x in str(score).replace("–", "-").split("-"))
        return h, a
    except (ValueError, TypeError):
        return None


def _team_rates(entry: dict) -> dict:
    """Per-team home/away goal rates from the league's stored team rows."""
    out = {}
    for team, row in (entry.get("teams") or {}).items():
        hn = int(row.get("home_matches") or 0)
        an = int(row.get("away_matches") or 0)
        out[team] = {
            "home_gf_per_game": round(row.get("home_gf", 0) / hn, 3) if hn else None,
            "home_ga_per_game": round(row.get("home_ga", 0) / hn, 3) if hn else None,
            "away_gf_per_game": round(row.get("away_gf", 0) / an, 3) if an else None,
            "away_ga_per_game": round(row.get("away_ga", 0) / an, 3) if an else None,
            "home_matches": hn, "away_matches": an,
        }
    return out


def _update_goal_bias(entry: dict, predicted_lambda_total, actual_total) -> None:
    """Cumulative goal bias: mean(actual total goals - predicted total).

    ``predicted_lambda_total`` is the locked total expected goals
    (lambda_home + lambda_away). Games with no predicted total are skipped,
    never fabricated — the bias is only ever a mean over games where the
    prediction is actually known.
    """
    if predicted_lambda_total is None:
        return
    try:
        diff = float(actual_total) - float(predicted_lambda_total)
    except (TypeError, ValueError):
        return
    entry["goal_bias_sum"] = float(entry.get("goal_bias_sum") or 0.0) + diff
    entry["goal_bias_n"] = int(entry.get("goal_bias_n") or 0) + 1
    entry["goal_bias"] = round(entry["goal_bias_sum"] / entry["goal_bias_n"], 3)


def learn_from_game(league, home, away, predicted_score, actual_score,
                    predicted_lambda=None, actual_goals=None, played=None) -> dict:
    """Append one finished game and, when there are enough rows, re-fit
    that league's goal model. Returns the league diagnostics.

    ``predicted_lambda`` is the locked total expected goals
    (lambda_home + lambda_away) for this game, or None when the lock did
    not store lambdas. ``played`` is the match date (ISO string or date);
    it defaults to today only when the caller does not know the date.
    Also stores per-team home/away goal rates, so the next fit can see
    which teams score/concede differently at home and away.
    """
    state = _read(STATE_FILE, {"leagues": {}})
    leagues = state.setdefault("leagues", {})
    entry = leagues.setdefault(str(league or "unknown"), {"rows": [], "rho": None,
                                                          "home_adv": None, "goal_bias": None,
                                                          "refit": False, "n_matches": 0})
    actual = _parse_score(actual_score)
    if actual is None:
        return {"league": league, "refit": False, "reason": "actual score not parseable"}
    if played is None:
        day = date.today().isoformat()
    elif isinstance(played, date):
        day = played.isoformat()
    else:
        day = str(played)[:10]
    row = {"date": day, "home": home, "away": away, "hg": actual[0], "ag": actual[1]}
    if row not in entry["rows"]:
        entry["rows"].append(row)
    entry["rows"] = entry["rows"][-MAX_ROWS_PER_LEAGUE:]
    entry["n_matches"] = len(entry["rows"])
    # Per-team home/away goal rates (goals for / against, split by venue).
    teams = entry.setdefault("teams", {})
    for name, venue, gf, ga in ((home, "home", actual[0], actual[1]),
                                (away, "away", actual[1], actual[0])):
        slot = teams.setdefault(name, {"home_matches": 0, "home_gf": 0, "home_ga": 0,
                                       "away_matches": 0, "away_gf": 0, "away_ga": 0})
        slot[f"{venue}_matches"] = int(slot.get(f"{venue}_matches") or 0) + 1
        slot[f"{venue}_gf"] = int(slot.get(f"{venue}_gf") or 0) + int(gf)
        slot[f"{venue}_ga"] = int(slot.get(f"{venue}_ga") or 0) + int(ga)
    # Goal bias: cumulative mean of (actual total - predicted total), over
    # games where the predicted total is actually known.
    _update_goal_bias(entry, predicted_lambda, actual[0] + actual[1])
    refit = False
    if len(entry["rows"]) >= MIN_ROWS_TO_REFIT:
        try:
            from app.models.goals import fit_goals

            rows = [(date.fromisoformat(r["date"]), r["home"], r["away"], r["hg"], r["ag"])
                    for r in entry["rows"]]
            model = fit_goals(rows)
            entry["rho"] = round(model.rho, 3)
            entry["home_adv"] = round(model.home_adv, 3)
            entry["model"] = model.method
            refit = True
        except Exception:  # noqa: BLE001 - keep the old diagnostics, do not crash grading
            pass
    entry["refit"] = refit
    _write(STATE_FILE, state)
    rates = _team_rates(entry)
    return {"league": league, "rho": entry.get("rho"), "home_adv": entry.get("home_adv"),
            "goal_bias": entry.get("goal_bias"), "refit": refit,
            "n_matches": entry["n_matches"],
            "team_rates": {t: rates[t] for t in (home, away) if t in rates}}


def team_home_away_rates(league: str) -> dict:
    """Per-team home/away goal rates stored for a league ({} when unknown)."""
    state = _read(STATE_FILE, {"leagues": {}})
    entry = (state.get("leagues") or {}).get(str(league or "unknown")) or {}
    return _team_rates(entry)


def diagnostics() -> dict:
    state = _read(STATE_FILE, {"leagues": {}})
    return {"leagues": [
        {"league": k, "rho": v.get("rho"), "home_adv": v.get("home_adv"),
         "goal_bias": v.get("goal_bias"), "n_matches": v.get("n_matches", 0),
         "refit": v.get("refit", False),
         "miss_counts": v.get("miss_counts") or {},
         "correction": v.get("correction", 1.0),
         "teams_tracked": len(v.get("teams") or {})}
        for k, v in sorted(state.get("leagues", {}).items())],
        "brains": brains()}


# ---------------------------------------------------------------- per-sport brains
# One brain per sport, each learning its own rules from graded games.
# Football brains are the league rows above; the other sports learn
# per-team win rates and head-to-head edges from winner outcomes.
SPORTS = ("basketball", "american_football", "ice_hockey", "baseball",
          "tennis", "boxing", "mma", "cricket")
BRAINS_FILE = "superbrain_sports.json"


def learn_sport_game(sport: str, home: str, away: str, predicted_winner: str | None,
                     actual_winner: str | None, predicted_score: str | None = None,
                     actual_score: str | None = None) -> dict:
    """Learn one graded game in a non-football sport. Winner outcomes only —
    no score is invented for sports that do not predict one."""
    if sport not in SPORTS:
        return {"sport": sport, "learned": False, "reason": f"No brain for '{sport}' — use the football league learner."}
    state = storage.read(BRAINS_FILE, {"sports": {}})
    brain = state.setdefault("sports", {}).setdefault(sport, {"games": 0, "correct": 0, "teams": {}})
    brain["games"] = int(brain.get("games") or 0) + 1
    correct = (predicted_winner is not None and actual_winner is not None
               and str(predicted_winner).strip().lower() == str(actual_winner).strip().lower())
    if correct:
        brain["correct"] = int(brain.get("correct") or 0) + 1
    for name, won in ((home, actual_winner == home), (away, actual_winner == away)):
        if not name:
            continue
        row = brain.setdefault("teams", {}).setdefault(name, {"games": 0, "wins": 0})
        row["games"] += 1
        row["wins"] += 1 if won else 0
    storage.write(BRAINS_FILE, state)
    return {"sport": sport, "learned": True, "games": brain["games"],
            "hit_pct": round(100 * brain.get("correct", 0) / brain["games"], 1) if brain["games"] else None}


def brains() -> list[dict]:
    state = storage.read(BRAINS_FILE, {"sports": {}})
    out = []
    for sport in SPORTS:
        brain = state.get("sports", {}).get(sport) or {}
        n = int(brain.get("games") or 0)
        teams = brain.get("teams") or {}
        best = sorted(teams.items(), key=lambda kv: -kv[1].get("wins", 0) / max(1, kv[1].get("games", 0)))[:3]
        out.append({"sport": sport, "games": n,
                    "hit_pct": round(100 * brain.get("correct", 0) / n, 1) if n else None,
                    "teams_tracked": len(teams),
                    "best_teams": [{"team": t, "games": r["games"], "wins": r["wins"]} for t, r in best]})
    return out


def trap_check(prob: float, sharp_prob: float | None, book_odds: float | None,
               fair_odds: float | None = None) -> dict:
    """Flag a trap: the model pick is short-priced but the sharp probability
    disagrees by 10+ points, or the crowd is paying far over the model's
    true price for the name."""
    if sharp_prob is not None and abs(float(sharp_prob) - float(prob)) >= 0.10:
        return {"trap": True,
                "reason": f"Sharp money disagrees: model {prob:.0%}, sharp "
                          f"{sharp_prob:.0%} — a {abs(sharp_prob - prob):.0%} gap."}
    if book_odds and fair_odds and book_odds < fair_odds * 0.8:
        return {"trap": True,
                "reason": f"Price is very short ({book_odds}) against the model's "
                          f"true price ({fair_odds}) — the crowd is paying for "
                          f"the name, not the chance."}
    return {"trap": False, "reason": None}


def second_opinion(prob: float, pick_label: str, biggest_risk: str | None = None) -> str:
    fail_pct = round((1.0 - float(prob)) * 100)
    text = (f"The case AGAINST {pick_label}: the model gives it "
            f"{prob:.0%}, which means it still fails about {fail_pct} times "
            f"in 100. ")
    if biggest_risk:
        text += f"The biggest risk is {biggest_risk}."
    else:
        text += "One late goal, one red card or one rotated line-up can turn it."
    return text
