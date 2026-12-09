"""Goal-accuracy push: xG blend, player/lineup/weather re-pricing, miss learning.

Everything here is layered on top of the fitted Dixon-Coles goal model in
``app.models.goals`` — no new model, no invented data.

* **xG blend** — when real per-team xG is known for both teams (e.g. PitchAPI
  shot xG), a second GoalModel is fitted on xG floats and the log-lambdas are
  blended with weight ``w = 0.35`` on the xG model. When xG is missing for
  either team the weight is 0 and the result is labelled
  "goals-only, no xG". xG is never invented.
* **Player adjustments** — the published What-If scenario rules, defined
  here and imported by ``app.whatif`` so there is exactly one copy of them.
  They are transparent scenario rules, not measured effects.
* **Lineup re-pricing** — when confirmed XIs are known, a missing star
  scorer applies the striker-out rule and a missing first-choice keeper
  applies the goalkeeper-out rule. When lineups are not known the result is
  capped with the ``[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]``
  banner and no adjustment is made.
* **Weather** — heavy rain / strong wind scale both lambdas down by the
  published factors; unknown weather means no adjustment.
* **Miss learning** — after a graded game, the miss is classified with
  ``accuracy._classify_miss``, a lesson is recorded, and per-league
  diagnostics are updated in the Super Brain state (miss counts by reason,
  goal bias, and a total-goals correction factor).

Total-goals correction, stated plainly: the stored factor is a **divisor**
applied to future lambdas (``adjusted = lam / correction``), clamped to
[0.95, 1.05]. Predicting too few goals lowers the divisor, which lifts
future lambdas; predicting too many goals raises it, which lowers them.
A factor of 1.0 means no correction.

No colours, themes or UI styling are touched anywhere in this module.
"""

from __future__ import annotations

import math
from datetime import date

from app.models.goals import fit_goals

# ------------------------------------------------------------------ constants
XG_BLEND_WEIGHT = 0.35
CORRECTION_MIN = 0.95
CORRECTION_MAX = 1.05
CORRECTION_STEP = 0.01
NO_XG_LABEL = "goals-only, no xG"
CAPPED_BANNER = "[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]"
WEATHER_UNKNOWN_LABEL = "weather unknown, no adjustment"

# ------------------------------------------------------------------ What-If rules
# The single canonical copy of the published scenario rules. ``app.whatif``
# imports RULES from here so the Lab and this module can never drift apart.
# Each rule is (label, function(lam_h, lam_a, team) -> (lam_h, lam_a)).
# team is "home" or "away" and names the side the change applies to.
RULES = {
    "striker_out": ("Star striker out", lambda lam_h, lam_a, team: (lam_h * 0.80, lam_a) if team == "home" else (lam_h, lam_a * 0.80)),
    "defender_out": ("Star defender out", lambda lam_h, lam_a, team: (lam_h, lam_a * 1.15) if team == "home" else (lam_h * 1.15, lam_a)),
    "goalkeeper_out": ("First-choice goalkeeper out", lambda lam_h, lam_a, team: (lam_h, lam_a * 1.20) if team == "home" else (lam_h * 1.20, lam_a)),
    "midfielder_out": ("Key midfielder out", lambda lam_h, lam_a, team: (lam_h * 0.90, lam_a) if team == "home" else (lam_h, lam_a * 0.90)),
    "returning_star": ("Returning star back in", lambda lam_h, lam_a, team: (lam_h * 1.08, lam_a) if team == "home" else (lam_h, lam_a * 1.08)),
    "heavy_rain": ("Heavy rain", lambda lam_h, lam_a, team: (lam_h * 0.92, lam_a * 0.92)),
    "strong_wind": ("Strong wind", lambda lam_h, lam_a, team: (lam_h * 0.95, lam_a * 0.95)),
    "red_card_60": ("Red card at 60' (10 men for 30')", lambda lam_h, lam_a, team: (lam_h * 0.92, lam_a) if team == "home" else (lam_h, lam_a * 0.92)),
}


# ------------------------------------------------------------------ xG blend
def fit_xg_model(rows: list[tuple[date, str, str, float, float]]):
    """Fit a GoalModel on per-team xG floats instead of goals.

    ``rows`` are (date, home, away, xg_home, xg_away) with real xG values
    (e.g. PitchAPI shot xG summed per team per match). The Maher fit works
    on floats exactly as it does on goal counts. Raises ValueError on too
    few rows, exactly like ``fit_goals`` — callers must not substitute
    invented xG to reach the minimum.
    """
    return fit_goals(rows)  # type: ignore[arg-type]


def blend_lambdas(lam_h_goals: float, lam_a_goals: float,
                  lam_h_xg: float | None, lam_a_xg: float | None,
                  xg_known: bool = True,
                  weight: float = XG_BLEND_WEIGHT) -> dict:
    """Blend goals-based and xG-based lambdas in log space.

    log lam = (1 - w) * log lam_goals + w * log lam_xg, with w = 0.35 when
    xG is known for both teams. When xG is missing for either team, w = 0
    and the result is labelled "goals-only, no xG".
    """
    if not xg_known or lam_h_xg is None or lam_a_xg is None:
        return {"lambda_home": float(lam_h_goals), "lambda_away": float(lam_a_goals),
                "weight": 0.0, "xg_known": False, "label": NO_XG_LABEL}
    w = float(weight)
    lam_h = math.exp((1.0 - w) * math.log(max(lam_h_goals, 1e-6)) + w * math.log(max(lam_h_xg, 1e-6)))
    lam_a = math.exp((1.0 - w) * math.log(max(lam_a_goals, 1e-6)) + w * math.log(max(lam_a_xg, 1e-6)))
    return {"lambda_home": float(lam_h), "lambda_away": float(lam_a),
            "weight": w, "xg_known": True,
            "label": f"xG blend (w={w:.2f})"}


def blend_models(goals_model, xg_model, home: str, away: str,
                 xg_known: bool = True, weight: float = XG_BLEND_WEIGHT) -> dict:
    """Blend the lambdas of a goals model and an xG model for one fixture."""
    lam_h_g, lam_a_g = goals_model.lambdas(home, away)
    if xg_model is None or not xg_known:
        return blend_lambdas(lam_h_g, lam_a_g, None, None, xg_known=False)
    lam_h_x, lam_a_x = xg_model.lambdas(home, away)
    return blend_lambdas(lam_h_g, lam_a_g, lam_h_x, lam_a_x,
                         xg_known=xg_known, weight=weight)


# ------------------------------------------------------------------ players
def apply_player_adjustments(lam_h: float, lam_a: float,
                             absences: list[dict] | None) -> dict:
    """Apply What-If rules for absent/returning players.

    ``absences`` is a list of {"rule": <RULES key>, "team": "home"|"away"}.
    Unknown rules are reported, not applied and never crash the caller.
    """
    cur_h, cur_a = float(lam_h), float(lam_a)
    applied = []
    for change in absences or []:
        rule = str((change or {}).get("rule") or "")
        team = str((change or {}).get("team") or "home")
        if rule not in RULES:
            applied.append({"rule": rule, "team": team, "applied": False,
                            "reason": f"Unknown rule '{rule}' — known rules: {', '.join(sorted(RULES))}."})
            continue
        label, fn = RULES[rule]
        before = (cur_h, cur_a)
        cur_h, cur_a = fn(cur_h, cur_a, team)
        applied.append({"rule": rule, "label": label, "team": team, "applied": True,
                        "lambda_home": f"{before[0]:.2f} → {cur_h:.2f}",
                        "lambda_away": f"{before[1]:.2f} → {cur_a:.2f}"})
    return {"lambda_home": cur_h, "lambda_away": cur_a, "applied": applied}


# ------------------------------------------------------------------ lineups
def _norm_name(value) -> str:
    return str(value or "").strip().lower()


def _player_names(xi) -> set[str] | None:
    """Normalise an XI to a set of lower-cased player names, or None if unknown."""
    if not xi:
        return None
    names = set()
    for entry in xi:
        if isinstance(entry, dict):
            name = entry.get("name") or entry.get("player") or entry.get("player_name")
        else:
            name = entry
        if name:
            names.add(_norm_name(name))
    return names or None


def _lookup(mapping: dict | None, team_name: str | None, side: str):
    if not mapping:
        return None
    if team_name and team_name in mapping:
        return mapping[team_name]
    return mapping.get(side)


def reprice_on_lineup(lam_h: float, lam_a: float, rho: float,
                      home_xi, away_xi, stars: dict | None = None,
                      keepers: dict | None = None,
                      home_team: str | None = None,
                      away_team: str | None = None) -> dict:
    """Re-price lambdas on confirmed lineups.

    ``stars`` maps team (by name, or "home"/"away") to that team's star
    scorer name; ``keepers`` maps team to its first-choice goalkeeper name.
    Star in the XI: no change. Star missing from the XI: the striker-out
    rule for that side. First-choice keeper missing: the goalkeeper-out
    rule (opponent lambda up). When either XI is unknown the result is
    capped with the banner and no adjustment is made.
    """
    base = {"lambda_home": float(lam_h), "lambda_away": float(lam_a), "rho": float(rho)}
    home_names = _player_names(home_xi)
    away_names = _player_names(away_xi)
    if home_names is None or away_names is None:
        return {**base, "applied": [], "capped": True, "banner": CAPPED_BANNER,
                "log": ["Lineups not known — no re-pricing applied; goal confidence capped."]}
    absences = []
    log = []
    for side, names, team in (("home", home_names, home_team), ("away", away_names, away_team)):
        star = _lookup(stars, team, side)
        if star:
            if _norm_name(star) in names:
                log.append(f"{side}: star scorer {star} is in the XI — no change.")
            else:
                absences.append({"rule": "striker_out", "team": side})
                log.append(f"{side}: star scorer {star} is NOT in the XI — striker-out rule applied.")
        keeper = _lookup(keepers, team, side)
        if keeper:
            if _norm_name(keeper) in names:
                log.append(f"{side}: first-choice goalkeeper {keeper} is in the XI — no change.")
            else:
                absences.append({"rule": "goalkeeper_out", "team": side})
                log.append(f"{side}: first-choice goalkeeper {keeper} is NOT in the XI — goalkeeper-out rule applied.")
    adjusted = apply_player_adjustments(lam_h, lam_a, absences)
    return {"lambda_home": adjusted["lambda_home"], "lambda_away": adjusted["lambda_away"],
            "rho": float(rho), "applied": adjusted["applied"], "capped": False,
            "banner": None, "log": log}


# ------------------------------------------------------------------ weather
def weather_adjust(lam_h: float, lam_a: float,
                   rain_mm: float | None, wind_kmh: float | None) -> dict:
    """Apply the published weather rules.

    Rain >= 5mm: both lambdas × 0.92. Wind >= 40 km/h: both × 0.95.
    Both conditions stack. None inputs mean weather is unknown and nothing
    is adjusted.
    """
    if rain_mm is None and wind_kmh is None:
        return {"lambda_home": float(lam_h), "lambda_away": float(lam_a),
                "applied": [], "label": WEATHER_UNKNOWN_LABEL}
    cur_h, cur_a = float(lam_h), float(lam_a)
    applied = []
    if rain_mm is not None and rain_mm >= 5:
        cur_h, cur_a = RULES["heavy_rain"][1](cur_h, cur_a, "home")
        applied.append({"rule": "heavy_rain", "label": RULES["heavy_rain"][0],
                        "rain_mm": rain_mm})
    if wind_kmh is not None and wind_kmh >= 40:
        cur_h, cur_a = RULES["strong_wind"][1](cur_h, cur_a, "home")
        applied.append({"rule": "strong_wind", "label": RULES["strong_wind"][0],
                        "wind_kmh": wind_kmh})
    label = "; ".join(a["label"] for a in applied) if applied else "weather known, below thresholds — no adjustment"
    return {"lambda_home": cur_h, "lambda_away": cur_a, "applied": applied, "label": label}


# ------------------------------------------------------------------ correction
def update_total_goals_correction(correction: float, reason: str,
                                  step: float = CORRECTION_STEP) -> float:
    """Move the total-goals correction divisor one step from a miss reason.

    tooFewGoals (model predicted too few goals) lowers the divisor, which
    lifts future lambdas; tooManyGoals raises it, which lowers them. All
    other reasons leave it unchanged. Clamped to [0.95, 1.05].
    """
    value = float(correction)
    if reason == "tooFewGoals":
        value -= float(step)
    elif reason == "tooManyGoals":
        value += float(step)
    return round(min(CORRECTION_MAX, max(CORRECTION_MIN, value)), 4)


def apply_lambda_correction(lam_h: float, lam_a: float, correction: float) -> tuple[float, float]:
    """Apply a stored correction divisor to a lambda pair."""
    c = float(correction) or 1.0
    return float(lam_h) / c, float(lam_a) / c


def league_lambda_correction(league: str) -> float:
    """Read a league's stored total-goals correction divisor (1.0 = none)."""
    from app import superbrain

    state = superbrain._read(superbrain.STATE_FILE, {"leagues": {}})
    entry = (state.get("leagues") or {}).get(str(league or "unknown")) or {}
    try:
        return float(entry.get("correction", 1.0))
    except (TypeError, ValueError):
        return 1.0


def corrected_lambdas(lam_h: float, lam_a: float, league: str) -> tuple[float, float]:
    """Apply a league's stored total-goals correction to a lambda pair."""
    return apply_lambda_correction(lam_h, lam_a, league_lambda_correction(league))


# ------------------------------------------------------------------ miss learning
def learn_from_miss(league, predicted, actual, predicted_lambda=None,
                    fixture_id=None, result_correct=None, exact_correct=None,
                    update_goal_bias: bool = True) -> dict:
    """Learn from one graded game: classify, record a lesson, update the
    league's diagnostics in the Super Brain state.

    * Exact hits change nothing (no lesson, no correction).
    * Misses record a lesson (via ``accuracy.record_lesson``) when a
      fixture id is given, count the miss reason, and move the
      total-goals correction divisor (tooFewGoals down, tooManyGoals up).
    * Goal bias (mean actual total goals minus mean predicted total) is
      updated cumulatively when ``predicted_lambda`` (total expected
      goals) is given — pass ``update_goal_bias=False`` when the caller
      (``accuracy.grade_finished``) already recorded this game's bias
      through ``superbrain.learn_from_game``, so it is never double-counted.

    Per-model re-weighting is NOT duplicated here: that stays with the
    SUPER AI Teacher (``superteacher.teach_from_model_results``), which
    this function deliberately does not call — there are no per-model
    outcomes to feed it from a single graded game. Never raises.
    """
    from app import accuracy, superbrain

    try:
        predicted = str(predicted or "")
        actual = str(actual or "")
        try:
            ph, pa = (int(x) for x in predicted.replace("–", "-").split("-"))
            ah, aa = (int(x) for x in actual.split("-"))
            exact = (ph, pa) == (ah, aa)
        except (ValueError, TypeError):
            exact = False
        if exact_correct is True:
            exact = True
        if exact:
            return {"league": league, "reason": "exact", "learned": True,
                    "lesson_recorded": False,
                    "correction": league_lambda_correction(league),
                    "miss_counts": {},
                    "goal_bias": None}
        reason = accuracy._classify_miss(predicted, actual)
        lesson_recorded = False
        if fixture_id is not None and (result_correct is False or exact_correct is False
                                        or result_correct is None):
            try:
                accuracy.record_lesson(fixture_id, predicted, actual, reason)
                lesson_recorded = True
            except Exception:  # noqa: BLE001 - a lesson must never break learning
                lesson_recorded = False
        state = superbrain._read(superbrain.STATE_FILE, {"leagues": {}})
        leagues = state.setdefault("leagues", {})
        entry = leagues.setdefault(str(league or "unknown"),
                                   {"rows": [], "rho": None, "home_adv": None,
                                    "goal_bias": None, "refit": False, "n_matches": 0})
        counts = entry.setdefault("miss_counts", {})
        counts[reason] = int(counts.get(reason, 0)) + 1
        entry["correction"] = update_total_goals_correction(
            entry.get("correction", 1.0), reason)
        goal_bias = entry.get("goal_bias")
        if update_goal_bias and predicted_lambda is not None:
            try:
                total_actual = ah + aa
                entry["goal_bias_sum"] = float(entry.get("goal_bias_sum") or 0.0) + (
                    total_actual - float(predicted_lambda))
                entry["goal_bias_n"] = int(entry.get("goal_bias_n") or 0) + 1
                goal_bias = round(entry["goal_bias_sum"] / entry["goal_bias_n"], 3)
                entry["goal_bias"] = goal_bias
            except (TypeError, ValueError):
                pass
        superbrain._write(superbrain.STATE_FILE, state)
        return {"league": league, "reason": reason, "learned": True,
                "lesson_recorded": lesson_recorded,
                "correction": entry["correction"],
                "miss_counts": dict(counts), "goal_bias": goal_bias}
    except Exception:  # noqa: BLE001 - miss learning must never crash grading
        return {"league": league, "reason": None, "learned": False,
                "lesson_recorded": False, "correction": 1.0,
                "miss_counts": {}, "goal_bias": None}
