"""What-If Lab — change one thing, see exactly what moves.

The user changes a single input — a star striker out, rain, a red card at
60', a different line-up — and the model re-prices the game from the same
Dixon-Coles lambdas, with the same stated adjustment for that change.
Every adjustment is a fixed, published rule (not a hidden tweak), and the
response shows the before/after lambdas, probabilities and top score, plus
exactly which rule moved what and by how much.

The rules themselves live in ``app.goal_accuracy`` (the single canonical
copy) and are imported here, so the Lab and the goal-accuracy module can
never drift apart:

- star striker out: that team's lambda × 0.80
- star defender out: opponent lambda × 1.15
- first-choice goalkeeper out: opponent lambda × 1.20
- heavy rain: both lambdas × 0.92 (fewer goals)
- strong wind: both lambdas × 0.95
- red card at 60' (team down to 10): that team's lambda × 0.75 from then on,
  applied as a 30-minute effect — × 0.92 on the full-game lambda
- key midfielder out: that team's lambda × 0.90
- returning star: that team's lambda × 1.08

These are transparent scenario rules, labelled as such — not measured
effects from a dataset. The Lab never claims a rule is a proven fact.
"""

from __future__ import annotations

from app.goal_accuracy import RULES
from app.models.goals import both_teams_score, goal_matrix, over_under, top_scorelines


def _probs(lam_h: float, lam_a: float, rho: float) -> dict:
    mat = goal_matrix(lam_h, lam_a, rho)
    # Outcome probabilities from the matrix: home win = i>j, draw = i==j.
    import numpy as np

    n = mat.shape[0]
    diff = np.subtract.outer(range(n), range(n))
    home_p = float(mat[diff > 0].sum())
    draw_p = float(mat[diff == 0].sum())
    away_p = float(mat[diff < 0].sum())
    btts_y, _ = both_teams_score(mat)
    over25, _ = over_under(mat, 2.5)
    top = top_scorelines(mat, 3)
    return {"home": round(home_p, 4), "draw": round(draw_p, 4), "away": round(away_p, 4),
            "btts_yes": round(float(btts_y), 4), "over25": round(float(over25), 4),
            "top_score": f"{top[0][0]}-{top[0][1]}" if top else None,
            "top_score_prob": round(float(top[0][2]), 4) if top else None}


def what_if(lam_h: float, lam_a: float, rho: float, changes: list[dict]) -> dict:
    """Apply one or more changes (each {"change": rule, "team": "home"|"away"})
    to a lambda pair and show exactly what moved."""
    base = _probs(lam_h, lam_a, rho)
    cur_h, cur_a = float(lam_h), float(lam_a)
    applied = []
    for change in changes or []:
        rule = str(change.get("change") or "")
        team = str(change.get("team") or "home")
        if rule not in RULES:
            applied.append({"change": rule, "applied": False,
                            "reason": f"Unknown change '{rule}' — known changes: {', '.join(sorted(RULES))}."})
            continue
        label, fn = RULES[rule]
        before = (cur_h, cur_a)
        cur_h, cur_a = fn(cur_h, cur_a, team)
        applied.append({"change": rule, "label": label, "team": team, "applied": True,
                        "lambda_home": f"{before[0]:.2f} → {cur_h:.2f}",
                        "lambda_away": f"{before[1]:.2f} → {cur_a:.2f}"})
    after = _probs(cur_h, cur_a, rho)
    applied_any = any(c.get("applied") for c in applied)
    deltas = ({k: round(after[k] - base[k], 4) for k in ("home", "draw", "away", "btts_yes", "over25")
               if isinstance(after.get(k), (int, float)) and isinstance(base.get(k), (int, float))}
              if applied_any else {})
    return {
        "mode": "What-If Lab",
        "base": {"lambda_home": round(float(lam_h), 2), "lambda_away": round(float(lam_a), 2), **base},
        "after": {"lambda_home": round(cur_h, 2), "lambda_away": round(cur_a, 2), **after},
        "deltas": deltas,
        "changes": applied,
        "biggest_move": max(deltas.items(), key=lambda kv: abs(kv[1]))[0] if deltas else None,
        "note": "Scenario rules are published, fixed adjustments — not measured "
                "effects. A What-If shows what the model would say if the rule "
                "held; it does not prove the rule.",
    }
