"""The 12 named engines behind RDK BETS.

Each engine is a pure function ``engine_<name>(game_data) -> dict`` with
``{"engine", "score", "signal", "source", "missing", "partial"}``:

* ``score`` is 0..1 or ``None``. For the side-edge engines (Form, xG, H2H,
  Injury & Lineup, Fatigue & Travel, Motivation, Sharp Money, Late Goals,
  Set-Piece & Goalkeeper) 1.0 favours the home side, 0.0 favours the away
  side and 0.5 is neutral. For Weather & Pitch 1.0 means conditions favour
  goals and 0.0 means they suppress goals. For Referee 1.0 means a
  card/penalty-heavy official. For Trap 1.0 means a strong trap signal.
* ``signal`` is the finding in plain English.
* ``source`` names where the numbers came from, or "not in the free feed".
* ``missing`` is True when the engine had no data at all — the score is
  then ``None`` and the signal says what is missing. Nothing is invented.
* ``partial`` is True when the engine scored from incomplete inputs.

``game_data`` is one dict the caller builds from real data. Keys used
(all optional — absence means missing, never guessed):

    home_form / away_form: {"results": ["W","D","L",...], "points": int,
                            "goals_for": float, "goals_against": float}
    xg_home / xg_away: real shot xG; xg_source: str naming the feed
    h2h: [{"date","home","away","hg","ag","competition"}, ...]
    lineups_known: bool; home_out / away_out: [player names out]
    weather: {"rain_mm": float, "wind_kmh": float, "temp_c": float}
    pitch: str describing the pitch, when known
    referee: {"name": str, "cards_per_game": float, "penalties_per_game": float,
              "games": int}
    home_rest_days / away_rest_days: int; travel_km: float
    home_position / away_position: int; home_stakes / away_stakes: str
    model_prob: float (model's probability for the pick)
    sharp_prob: float (Pinnacle sharp probability for the pick)
    book_odds / fair_odds: float
    home_late / away_late: {"for_per_game": float, "against_per_game": float}
    home_set_piece / away_set_piece: {"corners_per_game": float,
                                      "set_piece_goals": float}
    home_gk / away_gk: {"save_pct": float, "clean_sheet_rate": float}

Win rates and pausing live in ``engine_results.json`` via ``app.storage``
(and are read through module-level ``_read``/``_write`` so tests can
monkeypatch them). An engine under 40% right over 20+ graded games is
paused by the same rule the ensemble uses — see ``app.ensemble``.
"""

from __future__ import annotations

from app import storage
from app.ensemble import MIN_GAMES_TO_PAUSE, PAUSE_BELOW

RESULTS_FILE = "engine_results.json"

ENGINE_NAMES = (
    "form", "xg", "h2h", "injury_lineup", "weather_pitch", "referee",
    "fatigue_travel", "motivation", "sharp_money", "trap", "late_goals",
    "set_piece_gk",
)

ENGINE_LABELS = {
    "form": "Form",
    "xg": "xG",
    "h2h": "H2H",
    "injury_lineup": "Injury & Lineup",
    "weather_pitch": "Weather & Pitch",
    "referee": "Referee",
    "fatigue_travel": "Fatigue & Travel",
    "motivation": "Motivation",
    "sharp_money": "Sharp Money",
    "trap": "Trap",
    "late_goals": "Late Goals",
    "set_piece_gk": "Set-Piece & Goalkeeper",
}

ENGINE_DESCRIPTIONS = {
    "form": "Last-5 form, home and away split — 1.0 favours the home side.",
    "xg": "Real shot xG (PitchAPI where it feeds) — 1.0 favours the home side.",
    "h2h": "Head-to-head meetings — 1.0 favours the home side.",
    "injury_lineup": "Confirmed lineups and injuries — 1.0 favours the home side.",
    "weather_pitch": "Weather and pitch at kick-off — 1.0 favours goals, 0.0 suppresses them.",
    "referee": "Referee card and penalty history — 1.0 is a card/penalty-heavy official.",
    "fatigue_travel": "Rest days and travel — 1.0 favours the home side.",
    "motivation": "Table position and stakes — 1.0 favours the home side.",
    "sharp_money": "Pinnacle sharp probability — 1.0 is sharp money on the home side.",
    "trap": "Trap detector — 1.0 is a strong trap signal.",
    "late_goals": "Late-goal tendency (75'+) — 1.0 favours the home side.",
    "set_piece_gk": "Set-piece threat and goalkeepers — 1.0 favours the home side.",
}


def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def _result(name: str, score, signal: str, source: str,
            missing: bool = False, partial: bool = False) -> dict:
    return {"engine": name, "score": (round(float(score), 3) if score is not None else None),
            "signal": signal, "source": source, "missing": bool(missing),
            "partial": bool(partial)}


def _missing(name: str, what: str) -> dict:
    return _result(name, None, f"missing: {what}",
                   "not in the free feed", missing=True)


# ---------------------------------------------------------------- engines
def engine_form(game: dict) -> dict:
    home, away = (game or {}).get("home_form") or {}, (game or {}).get("away_form") or {}
    hp, ap = home.get("points"), away.get("points")
    if hp is None and ap is None and not home.get("results") and not away.get("results"):
        return _missing("form", "last-5 form for either side")
    partial = hp is None or ap is None
    if hp is None:
        hp = sum(3 if r == "W" else 1 if r == "D" else 0 for r in (home.get("results") or []))
    if ap is None:
        ap = sum(3 if r == "W" else 1 if r == "D" else 0 for r in (away.get("results") or []))
    score = 0.5 + max(-0.5, min(0.5, (hp - ap) / 15.0))
    return _result("form", score,
                   f"Form points: home {hp} vs away {ap} over the last 5 — "
                   f"{'home side in better form' if hp > ap else 'away side in better form' if ap > hp else 'form is level'}.",
                   "history cache (real results)", partial=partial)


def engine_xg(game: dict) -> dict:
    game = game or {}
    xh, xa = game.get("xg_home"), game.get("xg_away")
    if xh is None or xa is None:
        return _missing("xg", "real shot xG for one or both sides")
    score = 0.5 + max(-0.5, min(0.5, (float(xh) - float(xa)) / 2.0))
    return _result("xg", score,
                   f"Real xG: home {float(xh):.2f} vs away {float(xa):.2f} — "
                   f"{'home side creates the better chances' if xh > xa else 'away side creates the better chances' if xa > xh else 'chances are level'}.",
                   game.get("xg_source") or "real shot xG")


def engine_h2h(game: dict) -> dict:
    meetings = (game or {}).get("h2h") or []
    if not meetings:
        return _missing("h2h", "head-to-head meetings")
    recent = meetings[-5:]
    home_side = (game or {}).get("home")
    wins = draws = losses = 0
    for m in recent:
        if m.get("hg") is None or m.get("ag") is None:
            continue
        if home_side and m.get("home") == home_side:
            wins += 1 if m["hg"] > m["ag"] else 0
            draws += 1 if m["hg"] == m["ag"] else 0
            losses += 1 if m["hg"] < m["ag"] else 0
        elif home_side and m.get("away") == home_side:
            wins += 1 if m["ag"] > m["hg"] else 0
            draws += 1 if m["hg"] == m["ag"] else 0
            losses += 1 if m["ag"] < m["hg"] else 0
    played = wins + draws + losses
    if played == 0:
        return _missing("h2h", "head-to-head meetings with scores")
    score = _clamp01(0.5 + (wins - losses) / max(1, 2 * played))
    return _result("h2h", score,
                   f"Last {played} meetings: home side won {wins}, drew {draws}, lost {losses}.",
                   "history cache (real results)")


def engine_injury_lineup(game: dict) -> dict:
    game = game or {}
    if not game.get("lineups_known") and game.get("home_out") is None and game.get("away_out") is None:
        return _missing("injury_lineup", "confirmed lineups or injury lists")
    home_out = game.get("home_out") or []
    away_out = game.get("away_out") or []
    partial = not game.get("lineups_known")
    score = _clamp01(0.5 + 0.1 * (len(away_out) - len(home_out)))
    return _result("injury_lineup", score,
                   f"{'Lineups confirmed. ' if game.get('lineups_known') else 'Lineups not confirmed — injury lists only. '}"
                   f"Players out: home {len(home_out)} ({', '.join(home_out[:3]) or 'none named'}), "
                   f"away {len(away_out)} ({', '.join(away_out[:3]) or 'none named'}).",
                   game.get("injury_source") or "injury lists (where known)",
                   partial=partial)


def engine_weather_pitch(game: dict) -> dict:
    game = game or {}
    weather = game.get("weather") or {}
    rain, wind = weather.get("rain_mm"), weather.get("wind_kmh")
    if rain is None and wind is None and game.get("pitch") is None:
        return _missing("weather_pitch", "weather forecast or pitch condition")
    # Heavy rain / strong wind suppress goals; dry and calm favours them.
    rain_hit = 0.0 if rain is None else min(0.4, float(rain) / 10.0)
    wind_hit = 0.0 if wind is None else min(0.3, max(0.0, float(wind) - 20.0) / 60.0)
    score = _clamp01(0.5 + 0.2 - rain_hit - wind_hit)
    bits = []
    if rain is not None:
        bits.append(f"{float(rain):.1f}mm rain")
    if wind is not None:
        bits.append(f"{float(wind):.0f}km/h wind")
    if weather.get("temp_c") is not None:
        bits.append(f"{float(weather['temp_c']):.0f}°C")
    if game.get("pitch"):
        bits.append(f"pitch: {game['pitch']}")
    return _result("weather_pitch", score,
                   f"Kick-off conditions: {', '.join(bits) or 'partly known'} — "
                   f"{'heavy conditions, expect fewer goals' if score < 0.4 else 'conditions look fine for goals' if score > 0.6 else 'conditions are middling'}.",
                   game.get("weather_source") or "Open-Meteo forecast (where known)",
                   partial=(rain is None or wind is None))


def engine_referee(game: dict) -> dict:
    ref = (game or {}).get("referee") or {}
    cards, pens = ref.get("cards_per_game"), ref.get("penalties_per_game")
    if cards is None and pens is None:
        return _missing("referee", "referee card/penalty history")
    name = ref.get("name") or "the referee"
    card_score = 0.0 if cards is None else min(1.0, float(cards) / 6.0)
    pen_score = 0.0 if pens is None else min(1.0, float(pens) / 0.5)
    score = _clamp01(max(card_score, pen_score))
    return _result("referee", score,
                   f"{name}: {f'{float(cards):.1f} cards per game' if cards is not None else 'cards unknown'}"
                   f"{f', {float(pens):.2f} penalties per game' if pens is not None else ''} — "
                   f"{'a card/penalty-heavy official' if score >= 0.6 else 'not an unusually strict official'}.",
                   "referee history (where known)",
                   partial=(cards is None or pens is None))


def engine_fatigue_travel(game: dict) -> dict:
    game = game or {}
    hr, ar = game.get("home_rest_days"), game.get("away_rest_days")
    travel = game.get("travel_km")
    if hr is None and ar is None and travel is None:
        return _missing("fatigue_travel", "rest days or travel distance")
    rest_edge = 0.0
    if hr is not None and ar is not None:
        rest_edge = max(-0.3, min(0.3, (float(hr) - float(ar)) / 7.0))
    travel_edge = 0.0 if travel is None else min(0.2, float(travel) / 5000.0)
    score = _clamp01(0.5 + rest_edge + travel_edge)
    return _result("fatigue_travel", score,
                   f"Rest: home {hr if hr is not None else '?'} days, away {ar if ar is not None else '?'} days"
                   f"{f'; away travel {float(travel):.0f}km' if travel is not None else ''} — "
                   f"{'away side is the fresher one' if score < 0.45 else 'home side is the fresher one' if score > 0.55 else 'no real freshness gap'}.",
                   "fixture schedule (real dates)",
                   partial=(hr is None or ar is None))


def engine_motivation(game: dict) -> dict:
    game = game or {}
    hp, ap = game.get("home_position"), game.get("away_position")
    hs, as_ = game.get("home_stakes"), game.get("away_stakes")
    if hp is None and ap is None and not hs and not as_:
        return _missing("motivation", "league positions or stakes")
    pos_edge = 0.0
    if hp is not None and ap is not None:
        pos_edge = max(-0.3, min(0.3, (float(ap) - float(hp)) / 20.0))
    stake_edge = 0.0
    for stakes, sign in ((hs, 1), (as_, -1)):
        if stakes:
            s = str(stakes).lower()
            if any(k in s for k in ("title", "champions league", "europe", "promotion", "relegation", "must win")):
                stake_edge += 0.1 * sign
            elif "nothing" in s or "dead rubber" in s:
                stake_edge -= 0.1 * sign
    score = _clamp01(0.5 + pos_edge + stake_edge)
    return _result("motivation", score,
                   f"League: home {hp if hp is not None else '?'}th, away {ap if ap is not None else '?'}th"
                   f"{f'; home stakes: {hs}' if hs else ''}{f'; away stakes: {as_}' if as_ else ''}.",
                   "league table (real positions)",
                   partial=(hp is None or ap is None))


def engine_sharp_money(game: dict) -> dict:
    game = game or {}
    sharp, model = game.get("sharp_prob"), game.get("model_prob")
    if sharp is None:
        return _missing("sharp_money", "sharp (Pinnacle) probability")
    score = _clamp01(float(sharp))
    gap = "" if model is None else f" vs model {float(model):.0%}"
    return _result("sharp_money", score,
                   f"Sharp money puts the home side at {float(sharp):.0%}{gap} — "
                   f"{'sharp money backs the home side' if float(sharp) > 0.5 else 'sharp money is against the home side'}.",
                   game.get("sharp_source") or "Pinnacle sharp probability (where available)")


def engine_trap(game: dict) -> dict:
    from app.superbrain import trap_check

    game = game or {}
    prob, sharp = game.get("model_prob"), game.get("sharp_prob")
    book, fair = game.get("book_odds"), game.get("fair_odds")
    if prob is None and sharp is None and book is None:
        return _missing("trap", "model probability, sharp money or book price")
    if prob is None:
        return _result("trap", 0.0,
                       "No model probability to test for a trap — cannot call it a trap or clear it.",
                       "trap check (needs a model price)", partial=True)
    check = trap_check(float(prob), sharp, book, fair)
    if not check["trap"]:
        return _result("trap", 0.0, "No trap signal: the price and the sharp money agree with the model.",
                       "trap check (model vs sharp vs book)")
    gap = abs(float(sharp) - float(prob)) if sharp is not None else 0.2
    return _result("trap", _clamp01(gap * 3),
                   f"Trap flagged: {check['reason']}",
                   "trap check (model vs sharp vs book)")


def engine_late_goals(game: dict) -> dict:
    game = game or {}
    hl, al = game.get("home_late") or {}, game.get("away_late") or {}
    hf, af = hl.get("for_per_game"), al.get("for_per_game")
    if hf is None and af is None and hl.get("against_per_game") is None and al.get("against_per_game") is None:
        return _missing("late_goals", "75'+ scoring/conceding rates")
    hf = float(hf or 0.0)
    af = float(af or 0.0)
    score = _clamp01(0.5 + (hf - af) / 1.0)
    return _result("late_goals", score,
                   f"Late goals (75'+) per game: home scores {hf:.2f}, away scores {af:.2f} — "
                   f"{'home side is the late-goal threat' if hf > af else 'away side is the late-goal threat' if af > hf else 'no late-goal edge'}.",
                   "history cache, minute data where available",
                   partial=(hl.get("for_per_game") is None or al.get("for_per_game") is None))


def engine_set_piece_gk(game: dict) -> dict:
    game = game or {}
    hs, as_ = game.get("home_set_piece") or {}, game.get("away_set_piece") or {}
    hg, ag = game.get("home_gk") or {}, game.get("away_gk") or {}
    have_sp = hs.get("corners_per_game") is not None or as_.get("corners_per_game") is not None
    have_gk = hg.get("save_pct") is not None or ag.get("save_pct") is not None
    if not have_sp and not have_gk:
        return _missing("set_piece_gk", "corners/set-piece data or goalkeeper data")
    sp_edge = 0.0
    if hs.get("corners_per_game") is not None and as_.get("corners_per_game") is not None:
        sp_edge = max(-0.25, min(0.25, (float(hs["corners_per_game"]) - float(as_["corners_per_game"])) / 10.0))
    gk_edge = 0.0
    if hg.get("save_pct") is not None and ag.get("save_pct") is not None:
        gk_edge = max(-0.25, min(0.25, (float(hg["save_pct"]) - float(ag["save_pct"])) / 2.0))
    score = _clamp01(0.5 + sp_edge + gk_edge)
    bits = []
    if have_sp:
        bits.append(f"corners per game: home {hs.get('corners_per_game')}, away {as_.get('corners_per_game')}")
    if have_gk:
        bits.append(f"goalkeeper save %: home {hg.get('save_pct')}, away {ag.get('save_pct')}")
    return _result("set_piece_gk", score,
                   f"Set-pieces and goalkeepers: {'; '.join(bits)}.",
                   "set-piece / goalkeeper data (where available)",
                   partial=(not have_sp or not have_gk))


ENGINES = {
    "form": engine_form, "xg": engine_xg, "h2h": engine_h2h,
    "injury_lineup": engine_injury_lineup, "weather_pitch": engine_weather_pitch,
    "referee": engine_referee, "fatigue_travel": engine_fatigue_travel,
    "motivation": engine_motivation, "sharp_money": engine_sharp_money,
    "trap": engine_trap, "late_goals": engine_late_goals,
    "set_piece_gk": engine_set_piece_gk,
}


def run_all_engines(game_data: dict | None = None) -> dict:
    """Run all 12 engines on one game. Missing data is reported, never invented."""
    game_data = game_data or {}
    results = [ENGINES[name](game_data) for name in ENGINE_NAMES]
    scored = [r for r in results if r["score"] is not None]
    return {
        "home": game_data.get("home"), "away": game_data.get("away"),
        "league": game_data.get("league"),
        "engines": results,
        "scored": len(scored), "missing": sum(1 for r in results if r["missing"]),
        "partial": sum(1 for r in results if r["partial"] and not r["missing"]),
        "note": "Each engine scores only from data it actually has. "
                "Missing engines are listed as missing, never filled in.",
    }


# ---------------------------------------------------------------- grading / pausing
def _graded(engine_results: dict | None) -> dict:
    out = {}
    for name in ENGINE_NAMES:
        row = (engine_results or {}).get(name) or {}
        n = int(row.get("n", 0) or 0)
        correct = int(row.get("correct", 0) or 0)
        out[name] = {"n": n, "correct": correct,
                     "win_rate": round(100.0 * correct / n, 1) if n >= MIN_GAMES_TO_PAUSE else None}
    return out


def _paused_names(graded: dict) -> set:
    return {name for name in ENGINE_NAMES
            if graded[name]["n"] >= MIN_GAMES_TO_PAUSE
            and graded[name]["win_rate"] is not None
            and graded[name]["win_rate"] < 100 * PAUSE_BELOW}


def teach_engines(engine_results: dict | None = None) -> dict:
    """Grade the 12 engines from their graded outcomes and pause any under
    40% right over 20+ games — the same rule the ensemble Teacher uses.
    ``engine_results`` maps engine name -> {"n": games, "correct": right}."""
    graded = _graded(engine_results)
    paused = [{"engine": name, "n": graded[name]["n"], "win_rate": graded[name]["win_rate"],
               "reason": f"Paused: {graded[name]['win_rate']}% right over {graded[name]['n']} games (under 40%)."}
              for name in sorted(_paused_names(graded))]
    state = _read(RESULTS_FILE, {})
    state["graded"] = graded
    state["paused"] = [p["engine"] for p in paused]
    _write(RESULTS_FILE, state)
    return {"graded": graded, "paused": paused,
            "note": "An engine is paused only from graded games — never from a guess. "
                    "Paused engines still run and report; their vote is ignored."}


def record_engine_result(engine: str, correct: bool) -> dict:
    """Record one graded outcome for one engine. Returns its updated row."""
    if engine not in ENGINE_NAMES:
        raise ValueError(f"unknown engine: {engine}")
    state = _read(RESULTS_FILE, {})
    graded = state.get("graded") or {}
    row = graded.get(engine) or {"n": 0, "correct": 0}
    row = {"n": int(row.get("n", 0)) + 1,
           "correct": int(row.get("correct", 0)) + (1 if correct else 0)}
    row["win_rate"] = round(100.0 * row["correct"] / row["n"], 1) if row["n"] >= MIN_GAMES_TO_PAUSE else None
    graded[engine] = row
    state["graded"] = graded
    _write(RESULTS_FILE, state)
    return {"engine": engine, **row}


def engines_status(engine_results: dict | None = None, game_data: dict | None = None) -> dict:
    """Status of all 12 engines: working / partial / missing, win rate
    (None until 20+ graded games) and paused flag.

    With ``game_data`` the status is per-game: an engine that scored is
    working, one that scored from incomplete inputs is partial, one with
    no data is missing. Without game data the status reflects whether the
    engine's feed is currently available (history cache, PitchAPI, weather).
    """
    if engine_results is None:
        stored = _read(RESULTS_FILE, {})
        engine_results = {k: {"n": v.get("n", 0), "correct": v.get("correct", 0)}
                          for k, v in (stored.get("graded") or {}).items()}
    graded = _graded(engine_results)
    paused_names = _paused_names(graded)
    # Feed availability, used only when no game data is supplied.
    feed = _feed_status() if game_data is None else {}
    run = run_all_engines(game_data) if game_data is not None else None
    by_name = {r["engine"]: r for r in (run["engines"] if run else [])}
    out = []
    for name in ENGINE_NAMES:
        if run is not None:
            r = by_name[name]
            status = "missing" if r["missing"] else "partial" if r["partial"] else "working"
        else:
            status = feed.get(name, "missing")
        out.append({"engine": name, "label": ENGINE_LABELS[name],
                    "description": ENGINE_DESCRIPTIONS[name], "status": status,
                    "win_rate": graded[name]["win_rate"],
                    "graded_n": graded[name]["n"],
                    "paused": name in paused_names,
                    "note": "Win rate appears only after 20 graded games." if graded[name]["win_rate"] is None else None})
    return {"engines": out,
            "working": sum(1 for e in out if e["status"] == "working"),
            "partial": sum(1 for e in out if e["status"] == "partial"),
            "missing": sum(1 for e in out if e["status"] == "missing"),
            "paused": sorted(paused_names),
            "note": "Status is per-game when game data is supplied, otherwise "
                    "it reflects whether the engine's feed is currently available."}


def _feed_status() -> dict:
    """Cheap feed probes: history cache rows, PitchAPI, weather source."""
    status = {name: "missing" for name in ENGINE_NAMES}
    try:
        from app import history_cache

        rows = len(history_cache.load())
    except Exception:  # noqa: BLE001
        rows = 0
    if rows > 0:
        status.update({"form": "working", "h2h": "working", "late_goals": "partial",
                       "motivation": "partial", "fatigue_travel": "partial"})
    try:
        from app.integrations import pitchapi

        st = pitchapi.status()
        if st.get("enabled") and st.get("verified_feeding"):
            status["xg"] = "working"
        elif st.get("enabled"):
            status["xg"] = "partial"
    except Exception:  # noqa: BLE001
        pass
    try:
        from app import weather

        if weather.status.get("source"):
            status["weather_pitch"] = "working"
    except Exception:  # noqa: BLE001
        pass
    # No free feed carries confirmed lineups, referee history, sharp money,
    # set-piece or goalkeeper data reliably — those stay missing until a
    # feed proves otherwise.
    return status
