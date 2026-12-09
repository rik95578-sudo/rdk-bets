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


def learn_from_game(league, home, away, predicted_score, actual_score,
                    predicted_lambda=None, actual_goals=None) -> dict:
    """Append one finished game and, when there are enough rows, re-fit
    that league's goal model. Returns the league diagnostics."""
    state = _read(STATE_FILE, {"leagues": {}})
    leagues = state.setdefault("leagues", {})
    entry = leagues.setdefault(str(league or "unknown"), {"rows": [], "rho": None,
                                                          "home_adv": None, "goal_bias": None,
                                                          "refit": False, "n_matches": 0})
    actual = _parse_score(actual_score)
    if actual is None:
        return {"league": league, "refit": False, "reason": "actual score not parseable"}
    today = date.today().isoformat()
    row = {"date": today, "home": home, "away": away, "hg": actual[0], "ag": actual[1]}
    if row not in entry["rows"]:
        entry["rows"].append(row)
    entry["rows"] = entry["rows"][-MAX_ROWS_PER_LEAGUE:]
    entry["n_matches"] = len(entry["rows"])
    # Goal bias: mean actual goals minus mean expected goals, where the
    # expected total is known; otherwise track the raw goal rate.
    totals = [r["hg"] + r["ag"] for r in entry["rows"]]
    mean_actual = sum(totals) / len(totals) if totals else 0.0
    if predicted_lambda is not None:
        try:
            entry["goal_bias"] = round(mean_actual - float(predicted_lambda), 3)
        except (TypeError, ValueError):
            entry["goal_bias"] = None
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
    return {"league": league, "rho": entry.get("rho"), "home_adv": entry.get("home_adv"),
            "goal_bias": entry.get("goal_bias"), "refit": refit,
            "n_matches": entry["n_matches"]}


def diagnostics() -> dict:
    state = _read(STATE_FILE, {"leagues": {}})
    return {"leagues": [
        {"league": k, "rho": v.get("rho"), "home_adv": v.get("home_adv"),
         "goal_bias": v.get("goal_bias"), "n_matches": v.get("n_matches", 0),
         "refit": v.get("refit", False)}
        for k, v in sorted(state.get("leagues", {}).items())]}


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
