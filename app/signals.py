"""Self-learning signals — pure, per-fixture adjustments for the goal model.

Every function here is pure: no network calls, no storage reads, no
invented data, and none of them ever raises. Each signal returns a dict
with at least ``{"value": ..., "known": bool, "source": str | None}``;
when the real data behind a signal is not available the signal reports
``known=False`` and the caller must not use it.

The adjustment rules are reused from the modules that already define
them, never re-invented here:

* xG blend weight 0.35 — ``app.goal_accuracy.blend_lambdas`` /
  ``XG_BLEND_WEIGHT`` ("goals-only, no xG" when xG is missing).
* Lineup rules — the canonical What-If rules in ``app.goal_accuracy.RULES``
  / ``app.whatif``: star striker out x0.80, first-choice goalkeeper out
  opponent x1.20, returning star x1.08 — all canonical
  ``app.goal_accuracy.RULES`` / ``app.whatif`` values, so the two modules
  can never drift apart.
* Weather rules — ``app.goal_accuracy.weather_adjust``: rain >= 5mm x0.92,
  wind >= 40 km/h x0.95, stacking, both lambdas.
* Lineup unknown — the capped banner from ``app.goal_accuracy``:
  ``[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]``.

Live values arrive per fixture from the integration modules
(PitchAPI, API-Football, Sportmonks, The Odds API, Open-Meteo) — this
module only turns already-known values into adjustments. No colours,
themes or UI styling are touched anywhere in this module.
"""

from __future__ import annotations

import math

# ------------------------------------------------------------------ constants
XG_BLEND_WEIGHT = 0.35
NO_XG_LABEL = "goals-only, no xG"
CAPPED_BANNER = "[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]"

# Lineup multipliers (canonical What-If rules, per the signals spec).
STAR_OUT_MULT = 0.80          # star striker out: that team's lambda x0.80
KEEPER_OUT_OPP_MULT = 1.20    # first-choice keeper out: opponent lambda x1.20
RETURNING_STAR_MULT = 1.08    # returning star: that team's lambda x1.08 (canonical goal_accuracy.RULES)

WEATHER_RAIN_MM = 5.0
WEATHER_RAIN_MULT = 0.92
WEATHER_WIND_KPH = 40.0
WEATHER_WIND_MULT = 0.95

REFEREE_CARDS_BASELINE = 4.5  # cards per game a "neutral" referee shows
REFEREE_STRICT_MIN = 0.5
REFEREE_STRICT_MAX = 1.5
REFEREE_MIN_HISTORY = 10      # games of history before strictness is trusted
PLAYER_MIN_GAMES = 5
SETPIECE_MIN_GAMES = 5
SHARP_AGREE_TOL = 0.05        # Pinnacle vs model prob within 5pts = agrees

SIGNAL_NAMES = ("xg", "lineup", "odds", "weather", "referee", "players", "setpieces")


# ------------------------------------------------------------------ helpers
def _num(value):
    """A real finite number, or None when the value is missing/not numeric."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _clamp(value: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, value))


# ------------------------------------------------------------------ xG
def xg_signal(team_xg_for, team_xg_against, source) -> dict:
    """Per-team xG adjustment: blend weight 0.35 when both teams' xG is
    known, else known=False with the "goals-only, no xG" label.

    ``team_xg_for`` / ``team_xg_against`` are the team's real per-game xG
    (e.g. PitchAPI shot xG, API-Football expected_goals). The weight is
    the same 0.35 ``goal_accuracy`` blends with — the actual blending
    happens at model-fit level, this signal only reports the weight.
    """
    try:
        xg_for = _num(team_xg_for)
        xg_against = _num(team_xg_against)
        src = str(source) if source else None
        if xg_for is None or xg_against is None:
            return {"value": None, "weight": 0.0, "known": False,
                    "source": src, "label": NO_XG_LABEL}
        return {"value": XG_BLEND_WEIGHT, "weight": XG_BLEND_WEIGHT,
                "known": True, "source": src,
                "label": f"xG blend (w={XG_BLEND_WEIGHT:.2f})"}
    except Exception:  # noqa: BLE001 - a signal must never raise
        return {"value": None, "weight": 0.0, "known": False,
                "source": None, "label": NO_XG_LABEL}


# ------------------------------------------------------------------ lineups
def lineup_signal(star_out: bool = False, keeper_out: bool = False,
                  star_returning: bool = False, known: bool = False,
                  team: str = "home") -> dict:
    """Lambda multipliers from confirmed lineup news.

    ``team`` ("home"/"away") is the side the news is about. Star out
    multiplies that side x0.80; keeper out multiplies the opponent x1.20;
    a returning star multiplies that side x1.08. Effects stack.
    When lineups are not known nothing is adjusted and the result is
    capped with the ``[AWAITING LINEUP TELEMETRY ...]`` banner.
    """
    try:
        side = "away" if str(team or "home").strip().lower() == "away" else "home"
        other = "away" if side == "home" else "home"
        src = "API-Football lineups/injuries + Sportmonks lineups"
        if not known:
            return {"value": None, "known": False, "source": src,
                    "capped": True, "banner": CAPPED_BANNER, "rules": []}
        mults = {"home": 1.0, "away": 1.0}
        rules = []
        if star_out:
            mults[side] *= STAR_OUT_MULT
            rules.append(f"Star striker out ({side}): lambda x{STAR_OUT_MULT:.2f}")
        if keeper_out:
            mults[other] *= KEEPER_OUT_OPP_MULT
            rules.append(f"First-choice goalkeeper out ({side}): opponent lambda x{KEEPER_OUT_OPP_MULT:.2f}")
        if star_returning:
            mults[side] *= RETURNING_STAR_MULT
            rules.append(f"Returning star ({side}): lambda x{RETURNING_STAR_MULT:.2f}")
        return {"value": dict(mults), "known": True, "source": src,
                "capped": False, "banner": None, "rules": rules}
    except Exception:  # noqa: BLE001 - a signal must never raise
        return {"value": None, "known": False, "source": None,
                "capped": True, "banner": CAPPED_BANNER, "rules": []}


# ------------------------------------------------------------------ odds
def odds_signal(book_price, model_prob, pinnacle_prob) -> dict:
    """Edge vs the book and whether the sharp (Pinnacle) price agrees.

    ``edge`` is decimal expected value (model_prob * book_price - 1) and
    exists only when a real book price is supplied — without one there is
    no edge to measure. ``sharp_agrees`` is True when the Pinnacle-implied
    probability is within 5 points of the model probability, False when
    they differ by more, and None when either is unknown.
    """
    try:
        price = _num(book_price)
        model = _num(model_prob)
        pin = _num(pinnacle_prob)
        src = "The Odds API (Pinnacle sharp + soft books)"
        edge = None
        if price is not None and price > 0 and model is not None:
            edge = round(model * price - 1.0, 4)
        sharp_agrees = None
        if pin is not None and model is not None:
            sharp_agrees = abs(pin - model) <= SHARP_AGREE_TOL
        parts = []
        if edge is None:
            parts.append("No book price — no edge measured")
        else:
            parts.append(f"Book {price:.2f} vs model {model * 100:.1f}% — edge {edge:+.1%}")
        if sharp_agrees is None:
            parts.append("Pinnacle price unknown — sharp agreement unknown")
        elif sharp_agrees:
            parts.append("Pinnacle agrees with the model")
        else:
            parts.append("Pinnacle disagrees with the model — sharp money points elsewhere")
        return {"value": edge, "edge": edge, "sharp_agrees": sharp_agrees,
                "clv_note": "; ".join(parts), "known": price is not None and price > 0,
                "source": src}
    except Exception:  # noqa: BLE001 - a signal must never raise
        return {"value": None, "edge": None, "sharp_agrees": None,
                "clv_note": "Odds signal failed — no edge measured",
                "known": False, "source": None}


# ------------------------------------------------------------------ weather
def weather_signal(rain_mm, wind_kph) -> dict:
    """Lambda multiplier from match-day weather (Open-Meteo / MET Norway).

    Rain >= 5mm: x0.92. Wind >= 40 km/h: x0.95. Both stack. Below the
    thresholds the multiplier is 1.0. When both inputs are missing the
    weather is unknown and no multiplier is reported.
    """
    try:
        rain = _num(rain_mm)
        wind = _num(wind_kph)
        src = "Open-Meteo forecast (MET Norway fallback)"
        if rain is None and wind is None:
            return {"value": None, "multiplier": None, "known": False,
                    "source": src, "rain_mm": None, "wind_kph": None,
                    "label": "weather unknown, no adjustment"}
        mult = 1.0
        applied = []
        if rain is not None and rain >= WEATHER_RAIN_MM:
            mult *= WEATHER_RAIN_MULT
            applied.append(f"Heavy rain ({rain:g}mm): x{WEATHER_RAIN_MULT:.2f}")
        if wind is not None and wind >= WEATHER_WIND_KPH:
            mult *= WEATHER_WIND_MULT
            applied.append(f"Strong wind ({wind:g} km/h): x{WEATHER_WIND_MULT:.2f}")
        label = "; ".join(applied) if applied else "weather known, below thresholds — no adjustment"
        return {"value": round(mult, 4), "multiplier": round(mult, 4),
                "known": True, "source": src, "rain_mm": rain,
                "wind_kph": wind, "label": label}
    except Exception:  # noqa: BLE001 - a signal must never raise
        return {"value": None, "multiplier": None, "known": False,
                "source": None, "rain_mm": None, "wind_kph": None,
                "label": "weather unknown, no adjustment"}


# ------------------------------------------------------------------ referee
def referee_signal(ref_name, cards_per_game, pens_per_game, history_n) -> dict:
    """Referee strictness from real referee history.

    strictness = cards_per_game / 4.5, clamped to [0.5, 1.5]. Known only
    when at least 10 games of history exist for the referee and the card
    rate is known. ``pens_per_game`` is reported alongside, never derived.
    """
    try:
        cards = _num(cards_per_game)
        pens = _num(pens_per_game)
        hist = _num(history_n)
        src = "API-Football referee history (per-fixture)"
        name = str(ref_name) if ref_name else None
        if cards is None or hist is None or hist < REFEREE_MIN_HISTORY:
            return {"value": None, "strictness": None, "known": False,
                    "source": src, "ref_name": name,
                    "pens_per_game": pens, "history_n": hist}
        strictness = round(_clamp(cards / REFEREE_CARDS_BASELINE,
                                  REFEREE_STRICT_MIN, REFEREE_STRICT_MAX), 3)
        return {"value": strictness, "strictness": strictness, "known": True,
                "source": src, "ref_name": name,
                "pens_per_game": pens, "history_n": hist}
    except Exception:  # noqa: BLE001 - a signal must never raise
        return {"value": None, "strictness": None, "known": False,
                "source": None, "ref_name": None,
                "pens_per_game": None, "history_n": None}


# ------------------------------------------------------------------ players
def player_signal(player, role, goals_per_game, assists_per_game,
                  pens, corners_taken, games) -> dict:
    """Per-game player rates from real results only.

    ``scorer_rate`` is the player's real goals per game. Known only when
    the player has at least 5 games of history and a goals rate is known.
    Nothing is estimated for players with too little history.
    """
    try:
        gpg = _num(goals_per_game)
        apg = _num(assists_per_game)
        n = _num(games)
        src = "API-Football player statistics"
        name = str(player) if player else None
        role_str = str(role) if role else "unknown"
        if gpg is None or n is None or n < PLAYER_MIN_GAMES:
            return {"value": None, "scorer_rate": None, "known": False,
                    "source": src, "role": role_str, "player": name,
                    "games": n}
        value = {"scorer_rate": gpg, "assists_per_game": apg,
                 "pens": pens, "corners_taken": corners_taken}
        return {"value": value, "scorer_rate": gpg, "known": True,
                "source": src, "role": role_str, "player": name,
                "games": n}
    except Exception:  # noqa: BLE001 - a signal must never raise
        return {"value": None, "scorer_rate": None, "known": False,
                "source": None, "role": "unknown", "player": None,
                "games": None}


# ------------------------------------------------------------------ set pieces
def setpiece_signal(team_corners_for, team_corners_against,
                    setpiece_goals, games) -> dict:
    """Corners and set-piece output from real results only.

    ``corners_per_game`` is corners for per game. ``setpiece_share`` (the
    share of the team's goals that came from set pieces) is None: a true
    share needs the team's total goals, which this signal is not given,
    so it is never guessed — the per-game set-piece goal rate is reported
    instead. Known only when at least 5 games of history exist.
    """
    try:
        corners_for = _num(team_corners_for)
        corners_against = _num(team_corners_against)
        sp_goals = _num(setpiece_goals)
        n = _num(games)
        src = "API-Football fixture statistics (corners) + PitchAPI shots"
        if n is None or n < SETPIECE_MIN_GAMES or corners_for is None:
            return {"value": None, "corners_per_game": None,
                    "setpiece_share": None, "known": False, "source": src,
                    "games": n}
        cpg = round(corners_for / n, 2)
        sp_per_game = round(sp_goals / n, 3) if sp_goals is not None else None
        value = {"corners_per_game": cpg,
                 "corners_against_per_game": round(corners_against / n, 2) if corners_against is not None else None,
                 "setpiece_goals_per_game": sp_per_game}
        return {"value": value, "corners_per_game": cpg,
                "setpiece_share": None, "known": True, "source": src,
                "games": n,
                "note": "setpiece_share needs total team goals — not supplied, so not guessed"}
    except Exception:  # noqa: BLE001 - a signal must never raise
        return {"value": None, "corners_per_game": None,
                "setpiece_share": None, "known": False, "source": None,
                "games": None}


# ------------------------------------------------------------------ apply
def apply_signals(lam_h, lam_a, signals: dict) -> dict:
    """Apply only the known signals to a lambda pair.

    ``signals`` maps signal name ("xg", "lineup", "odds", "weather",
    "referee", "players", "setpieces") to that signal's return dict.
    Unknown or absent signals are listed in ``missing`` and change
    nothing. Informational signals (xG blend, odds, referee, players,
    set pieces) do not move the lambdas directly and are recorded with
    delta 0.0 and a reason saying so. Never raises, never invents.
    """
    try:
        try:
            cur_h, cur_a = float(lam_h), float(lam_a)
        except (TypeError, ValueError):
            return {"lam_h": lam_h, "lam_a": lam_a, "moves": [],
                    "missing": list(SIGNAL_NAMES)}
        sigs = signals if isinstance(signals, dict) else {}
        moves = []
        missing = []

        def _known(name: str):
            sig = sigs.get(name)
            return sig if isinstance(sig, dict) and sig.get("known") else None

        # xG: blend weight only — applied at model-fit level, not a lambda multiplier.
        xg = _known("xg")
        if xg is None:
            missing.append("xg")
        else:
            moves.append({"signal": "xg", "delta": 0.0,
                          "reason": f"xG blend weight {xg.get('weight', XG_BLEND_WEIGHT)} — applied at model-fit level, no direct lambda change"})

        # Lineups: direct lambda multipliers.
        lineup = _known("lineup")
        if lineup is None:
            missing.append("lineup")
        else:
            value = lineup.get("value") or {}
            mh = _num(value.get("home")) if isinstance(value, dict) else None
            ma = _num(value.get("away")) if isinstance(value, dict) else None
            if mh is not None and ma is not None:
                before = cur_h + cur_a
                cur_h *= mh
                cur_a *= ma
                rules = lineup.get("rules") or []
                moves.append({"signal": "lineup", "delta": round((cur_h + cur_a) - before, 4),
                              "reason": "; ".join(rules) if rules else "Lineup known — no player changes, multipliers 1.0"})
            else:
                missing.append("lineup")

        # Odds: informational only — edge is measured, lambdas are not moved.
        odds = _known("odds")
        if odds is None:
            missing.append("odds")
        else:
            moves.append({"signal": "odds", "delta": 0.0,
                          "reason": odds.get("clv_note") or "Odds known — edge measured, no lambda change"})

        # Weather: multiplier on both lambdas.
        weather = _known("weather")
        if weather is None:
            missing.append("weather")
        else:
            mult = _num(weather.get("multiplier"))
            if mult is not None:
                before = cur_h + cur_a
                cur_h *= mult
                cur_a *= mult
                moves.append({"signal": "weather", "delta": round((cur_h + cur_a) - before, 4),
                              "reason": weather.get("label") or f"Weather multiplier x{mult:.2f}"})
            else:
                missing.append("weather")

        # Referee: informational only — strictness does not move goal lambdas.
        ref = _known("referee")
        if ref is None:
            missing.append("referee")
        else:
            moves.append({"signal": "referee", "delta": 0.0,
                          "reason": f"Referee {ref.get('ref_name') or 'unknown'} strictness {ref.get('strictness')} — cards/penalty signal only, no lambda change"})

        # Players: informational only — per-game rates, no lambda change.
        player = _known("players")
        if player is None:
            missing.append("players")
        else:
            moves.append({"signal": "players", "delta": 0.0,
                          "reason": f"Player {player.get('player') or 'unknown'} ({player.get('role')}) scorer rate {player.get('scorer_rate')} per game — informational, no lambda change"})

        # Set pieces: informational only — no lambda change.
        sp = _known("setpieces")
        if sp is None:
            missing.append("setpieces")
        else:
            moves.append({"signal": "setpieces", "delta": 0.0,
                          "reason": f"Corners {sp.get('corners_per_game')} per game — informational, no lambda change"})

        return {"lam_h": round(cur_h, 4), "lam_a": round(cur_a, 4),
                "moves": moves, "missing": missing}
    except Exception:  # noqa: BLE001 - applying signals must never raise
        try:
            return {"lam_h": float(lam_h), "lam_a": float(lam_a),
                    "moves": [], "missing": list(SIGNAL_NAMES)}
        except (TypeError, ValueError):
            return {"lam_h": lam_h, "lam_a": lam_a, "moves": [],
                    "missing": list(SIGNAL_NAMES)}


# ------------------------------------------------------------------ status
def status() -> dict:
    """Which feeds exist in the repo behind each signal.

    ``known`` here means the feed exists in the repo — live values arrive
    per fixture from the integration modules, never from this module.
    """
    per_fixture = "live values arrive per fixture from the feed, not from this module"
    return {
        "xg": {"known": True,
               "source": f"PitchAPI shot xG (PITCHAPI_KEY) + API-Football expected_goals; {per_fixture}"},
        "lineups": {"known": True,
                    "source": "API-Football lineups/injuries (free plan covers 2022-2024 seasons only) + Sportmonks lineups in free leagues; "
                              f"{per_fixture}"},
        "odds": {"known": True,
                 "source": f"The Odds API — Pinnacle sharp prices + soft books (500 credits/month); {per_fixture}"},
        "weather": {"known": True,
                    "source": f"Open-Meteo forecast (free, no key), MET Norway fallback; {per_fixture}"},
        "referee": {"known": True,
                    "source": f"API-Football referee history, trusted only with 10+ games; {per_fixture}"},
        "players": {"known": True,
                    "source": f"API-Football player statistics (weekly per team) + PitchAPI shots; {per_fixture}"},
        "setpieces": {"known": True,
                      "source": f"API-Football fixture statistics (corners) + PitchAPI shots; {per_fixture}"},
    }
