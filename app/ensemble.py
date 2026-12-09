"""20-model ensemble: a weighted vote across RDK's own signals.

Every model gives a 1X2 probability triple (home, draw, away) for football,
or a (home, away) pair for two-outcome sports — the caller supplies only the
models it actually has numbers for. Models with no data are excluded and
their weight is redistributed; they are listed as missing, never invented.

Weights start equal-ish (Dixon-Coles and RDK AI heaviest, because they are
the two engines with a real held-out record) and are learned from the locked
accuracy record: ``learn_weights`` re-weights from per-model graded outcomes
and pauses any model under 40% right over 20+ games. Until a model has been
graded, its weight is its prior — labelled as such.
"""

from __future__ import annotations

# (model, prior weight, what it is) — 20 models, in RDK's own terms.
MODELS = (
    ("dixon_coles", 0.14, "Dixon-Coles Poisson goal model"),
    ("rdk_ai", 0.14, "RDK AI gradient-boosting ensemble"),
    ("elo", 0.08, "Elo / ClubElo ratings"),
    ("form", 0.06, "Last-5 form, home and away split"),
    ("xg", 0.07, "Real shot xG (PitchAPI where it feeds, else missing)"),
    ("h2h", 0.05, "Head-to-head in this league"),
    ("home_advantage", 0.05, "League home advantage from the fitted model"),
    ("fatigue_rest", 0.04, "Rest days and fixture congestion"),
    ("motivation", 0.04, "Table position, cup/qualification stakes"),
    ("weather", 0.03, "Weather at kick-off (Open-Meteo, where known)"),
    ("referee", 0.03, "Referee card/penalty history (where known)"),
    ("walters", 0.04, "Walters true price — model's own price vs book price"),
    ("sharp_money", 0.05, "Pinnacle sharp probability vs soft books"),
    ("market_blend", 0.05, "De-vigged market probabilities"),
    ("momentum", 0.03, "Last-3 goal difference trend"),
    ("defence", 0.03, "Goals conceded per game, home/away split"),
    ("attack", 0.03, "Goals scored per game, home/away split"),
    ("set_piece", 0.02, "Corners / set-piece threat (where data exists)"),
    ("lineups", 0.05, "Confirmed lineups / injuries (where known)"),
    ("late_goals", 0.02, "Late-goal tendency (75'+ scoring/conceding)"),
)

MODEL_NAMES = tuple(m[0] for m in MODELS)
PRIOR_WEIGHTS = {name: w for name, w, _ in MODELS}
MIN_GAMES_TO_PAUSE = 20
PAUSE_BELOW = 0.40


def _norm(probs) -> tuple[float, float, float]:
    if len(probs) == 2:
        h, a = float(probs[0]), float(probs[1])
        return h, 0.0, a
    h, d, a = (float(p) for p in probs[:3])
    total = h + d + a
    if total <= 0:
        return (1 / 3, 1 / 3, 1 / 3)
    return (h / total, d / total, a / total)


def ensemble_vote(signals: dict, weights: dict | None = None) -> dict:
    """Weighted vote. ``signals`` maps model name -> (home, draw, away) or
    (home, away). Unknown models are ignored; missing models are reported."""
    weights = weights or PRIOR_WEIGHTS
    used, missing = {}, []
    for name in MODEL_NAMES:
        if name in signals and signals[name] is not None:
            used[name] = _norm(signals[name])
        else:
            missing.append(name)
    if not used:
        return {"home": 1 / 3, "draw": 1 / 3, "away": 1 / 3,
                "models_used": [], "models_missing": missing,
                "weights": {}, "note": "No model had numbers for this game."}
    total_w = sum(float(weights.get(n, 0)) for n in used) or 1.0
    home = sum(float(weights.get(n, 0)) * p[0] for n, p in used.items()) / total_w
    draw = sum(float(weights.get(n, 0)) * p[1] for n, p in used.items()) / total_w
    away = sum(float(weights.get(n, 0)) * p[2] for n, p in used.items()) / total_w
    total = home + draw + away or 1.0
    return {
        "home": round(home / total, 4), "draw": round(draw / total, 4),
        "away": round(away / total, 4),
        "models_used": sorted(used),
        "models_missing": missing,
        "weights": {n: round(float(weights.get(n, 0)) / total_w, 3) for n in used},
        "spread": round(max(p[0] for p in used.values()) - min(p[0] for p in used.values()), 3),
        "note": f"{len(used)} of {len(MODEL_NAMES)} models voted; "
                f"{len(missing)} had no data and were excluded, not guessed.",
    }


def learn_weights(model_results: dict, prior: dict | None = None) -> dict:
    """Re-weight from graded outcomes: ``model_results`` maps model name ->
    {"n": games graded, "correct": right calls}. A model under 40% over
    20+ games is paused (weight 0) and listed; everything else is scaled
    by its hit rate relative to a 50% baseline, clamped 0.5x–1.5x."""
    prior = dict(prior or PRIOR_WEIGHTS)
    weights, paused, graded = {}, [], {}
    for name in MODEL_NAMES:
        row = (model_results or {}).get(name) or {}
        n, correct = int(row.get("n", 0) or 0), int(row.get("correct", 0) or 0)
        hit = (correct / n) if n else None
        graded[name] = {"n": n, "correct": correct, "hit_pct": round(100 * hit, 1) if hit is not None else None}
        if n >= MIN_GAMES_TO_PAUSE and hit is not None and hit < PAUSE_BELOW:
            weights[name] = 0.0
            paused.append({"model": name, "n": n, "hit_pct": graded[name]["hit_pct"],
                           "reason": f"Paused: {graded[name]['hit_pct']}% right over {n} games (under 40%)."})
        elif hit is None:
            weights[name] = prior[name]
        else:
            weights[name] = round(prior[name] * min(1.5, max(0.5, hit / 0.5)), 4)
    total = sum(weights.values()) or 1.0
    return {"weights": {k: round(v / total, 4) for k, v in weights.items()},
            "paused": paused, "graded": graded,
            "note": "Weights are learned only from graded games. A model with "
                    "no graded games keeps its prior weight, labelled ungraded."}
