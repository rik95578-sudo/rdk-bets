"""Engines + Analysis tests. Pure functions only — no network, no disk
(except the engine results store, which is monkeypatched here)."""

from datetime import datetime, timedelta, timezone

import pytest

from app import analysis, engines
from app.engines import ENGINE_NAMES, run_all_engines

UTC = timezone.utc


def _match(date, home, away, hg, ag, **extra):
    row = {"date": date, "home": home, "away": away, "hg": hg, "ag": ag,
           "competition": "Premier League"}
    row.update(extra)
    return row


def _game(**extra):
    game = {"home": "Arsenal", "away": "Chelsea", "league": "Premier League",
            "home_form": {"results": ["W", "W", "D", "W", "L"], "points": 10},
            "away_form": {"results": ["L", "D", "L", "W", "L"], "points": 4},
            "xg_home": 1.9, "xg_away": 1.1, "xg_source": "PitchAPI",
            "h2h": [_match("2026-01-01", "Arsenal", "Chelsea", 2, 0),
                    _match("2025-08-01", "Chelsea", "Arsenal", 1, 1),
                    _match("2025-03-01", "Arsenal", "Chelsea", 3, 1)],
            "lineups_known": True, "home_out": [], "away_out": ["Star Striker"],
            "weather": {"rain_mm": 0.0, "wind_kmh": 12.0, "temp_c": 14.0},
            "referee": {"name": "M. Oliver", "cards_per_game": 4.2, "penalties_per_game": 0.3, "games": 40},
            "home_rest_days": 6, "away_rest_days": 3, "travel_km": 320,
            "home_position": 2, "away_position": 9,
            "home_stakes": "title race", "away_stakes": "mid-table",
            "model_prob": 0.62, "sharp_prob": 0.60, "book_odds": 1.85, "fair_odds": 1.75,
            "home_late": {"for_per_game": 0.5, "against_per_game": 0.1},
            "away_late": {"for_per_game": 0.1, "against_per_game": 0.4},
            "home_set_piece": {"corners_per_game": 6.5},
            "away_set_piece": {"corners_per_game": 4.0},
            "home_gk": {"save_pct": 0.75}, "away_gk": {"save_pct": 0.68}}
    game.update(extra)
    return game


# ---------------------------------------------------------------- D. Engines
def test_all_twelve_engines_exist_and_score():
    result = run_all_engines(_game())
    assert [e["engine"] for e in result["engines"]] == list(ENGINE_NAMES)
    assert result["scored"] == 12
    assert result["missing"] == 0
    for row in result["engines"]:
        assert row["score"] is None or 0.0 <= row["score"] <= 1.0
        assert row["signal"] and row["source"]


def test_empty_game_reports_every_engine_missing():
    result = run_all_engines({})
    assert result["scored"] == 0
    assert result["missing"] == 12
    for row in result["engines"]:
        assert row["score"] is None
        assert row["missing"] is True
        assert row["signal"].startswith("missing:")


def test_form_engine_favours_the_in_form_side():
    assert engines.engine_form(_game())["score"] > 0.5
    weak_home = _game(home_form={"results": ["L", "L", "L", "L", "L"], "points": 0})
    assert engines.engine_form(weak_home)["score"] < 0.5
    assert engines.engine_form({})["missing"] is True


def test_xg_engine_needs_real_xg_and_never_invents_it():
    row = engines.engine_xg(_game())
    assert row["score"] > 0.5
    assert row["source"] == "PitchAPI"
    missing = engines.engine_xg({"home": "Arsenal", "away": "Chelsea"})
    assert missing["score"] is None and missing["missing"] is True


def test_h2h_engine_counts_real_meetings():
    row = engines.engine_h2h(_game())
    assert row["score"] > 0.5  # Arsenal won 2 of 3
    assert "won 2" in row["signal"]
    assert engines.engine_h2h({"h2h": []})["missing"] is True


def test_injury_engine_counts_out_players():
    row = engines.engine_injury_lineup(_game())
    assert row["score"] > 0.5  # away has a star out
    assert "Star Striker" in row["signal"]
    assert engines.engine_injury_lineup({})["missing"] is True


def test_weather_engine_suppresses_goals_in_heavy_rain():
    dry = engines.engine_weather_pitch(_game())
    wet = engines.engine_weather_pitch(_game(weather={"rain_mm": 12.0, "wind_kmh": 55.0}))
    assert wet["score"] < dry["score"]
    assert engines.engine_weather_pitch({})["missing"] is True


def test_referee_engine_flags_a_strict_official():
    strict = engines.engine_referee(_game())
    assert strict["score"] >= 0.6
    assert engines.engine_referee({})["missing"] is True


def test_fatigue_engine_favours_the_rested_side():
    row = engines.engine_fatigue_travel(_game())
    assert row["score"] > 0.5  # away only 3 days rest + travel
    assert engines.engine_fatigue_travel({})["missing"] is True


def test_motivation_engine_uses_table_position():
    row = engines.engine_motivation(_game())
    assert row["score"] > 0.5
    assert "2th" in row["signal"] and "9th" in row["signal"]


def test_sharp_money_engine_reports_the_sharp_number():
    row = engines.engine_sharp_money(_game())
    assert row["score"] == pytest.approx(0.60)
    assert engines.engine_sharp_money({})["missing"] is True


def test_trap_engine_flags_sharp_disagreement():
    trap_game = _game(model_prob=0.70, sharp_prob=0.45, book_odds=1.30, fair_odds=1.60)
    row = engines.engine_trap(trap_game)
    assert row["score"] > 0
    assert "Trap flagged" in row["signal"]
    clean = engines.engine_trap(_game())
    assert clean["score"] == 0.0
    assert engines.engine_trap({})["missing"] is True


def test_late_goals_and_set_piece_engines():
    assert engines.engine_late_goals(_game())["score"] > 0.5
    assert engines.engine_set_piece_gk(_game())["score"] > 0.5
    assert engines.engine_late_goals({})["missing"] is True
    assert engines.engine_set_piece_gk({})["missing"] is True
    # Set-piece data alone is partial, not missing.
    partial = engines.engine_set_piece_gk({"home_set_piece": {"corners_per_game": 7.0},
                                           "away_set_piece": {"corners_per_game": 3.0}})
    assert partial["missing"] is False and partial["partial"] is True


def test_teach_engines_pauses_under_40_over_20(monkeypatch):
    store = {}
    monkeypatch.setattr(engines, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(engines, "_write", lambda name, value: store.__setitem__(name, value))
    results = {"form": {"n": 25, "correct": 8}, "xg": {"n": 25, "correct": 20}}
    taught = engines.teach_engines(results)
    assert taught["paused"][0]["engine"] == "form"
    assert taught["graded"]["form"]["win_rate"] == pytest.approx(32.0)
    assert taught["graded"]["xg"]["win_rate"] == pytest.approx(80.0)
    # Under 20 graded games: win rate stays None, nothing pauses.
    taught2 = engines.teach_engines({"form": {"n": 10, "correct": 2}})
    assert taught2["graded"]["form"]["win_rate"] is None
    assert taught2["paused"] == []


def test_engines_status_reports_win_rate_and_pause(monkeypatch):
    store = {}
    monkeypatch.setattr(engines, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(engines, "_write", lambda name, value: store.__setitem__(name, value))
    status = engines.engines_status(
        {"form": {"n": 30, "correct": 9}, "xg": {"n": 30, "correct": 21}},
        game_data=_game())
    assert len(status["engines"]) == 12
    by_name = {e["engine"]: e for e in status["engines"]}
    assert by_name["form"]["win_rate"] == pytest.approx(30.0)
    assert by_name["form"]["paused"] is True
    assert by_name["xg"]["paused"] is False
    assert by_name["xg"]["win_rate"] == pytest.approx(70.0)
    assert by_name["form"]["status"] == "working"
    assert status["working"] == 12
    # A game with no data: every engine missing.
    empty = engines.engines_status({}, game_data={})
    assert empty["missing"] == 12
    assert empty["engines"][0]["win_rate"] is None


def test_record_engine_result_accumulates(monkeypatch):
    store = {}
    monkeypatch.setattr(engines, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(engines, "_write", lambda name, value: store.__setitem__(name, value))
    for _ in range(3):
        engines.record_engine_result("form", True)
    row = engines.record_engine_result("form", False)
    assert row["n"] == 4 and row["correct"] == 3
    assert row["win_rate"] is None  # under 20 graded
    with pytest.raises(ValueError):
        engines.record_engine_result("nope", True)


# ---------------------------------------------------------------- E1. Deep Analysis
def test_deep_analysis_labels_every_section_with_a_source():
    game = _game(predicted_score="2-1", confidence=72, top_prob=0.45)
    out = analysis.deep_analysis(game)
    assert out["verdict"] == "BET"
    assert out["predicted_score"] == "2-1"
    titles = [s["title"] for s in out["sections"]]
    for want in ("Form", "Goals", "xG", "Head-to-head", "Injuries & lineups",
                 "Motivation", "Weather & pitch", "Referee", "Sharp money",
                 "Verdict", "What could go wrong"):
        assert want in titles
    for section in out["sections"]:
        assert section["source"]
        assert section["text"]


def test_deep_analysis_marks_unknown_sections_not_in_feed():
    out = analysis.deep_analysis({"home": "Arsenal", "away": "Chelsea"})
    by_title = {s["title"]: s for s in out["sections"]}
    assert by_title["xG"]["source"] == analysis.NOT_IN_FEED
    assert by_title["Referee"]["source"] == analysis.NOT_IN_FEED
    assert out["verdict"] == "WATCH"


def test_deep_analysis_trap_verdict():
    out = analysis.deep_analysis(_game(trap=True, confidence=80))
    assert out["verdict"] == "TRAP"


# ---------------------------------------------------------------- E2. Charts
def test_charts_form_last_10_and_real_xg_only(monkeypatch):
    from app import accuracy as accuracy_mod

    monkeypatch.setattr(accuracy_mod, "accuracy_summary",
                        lambda: {"total": 10, "result_pct": 60.0, "exact_pct": 10.0,
                                 "by_league": [], "by_market": [], "by_confidence": []})
    matches = [
        _match("2026-11-01", "Arsenal", "Chelsea", 2, 1, xg_home=1.8, xg_away=0.9),
        _match("2026-11-08", "Arsenal", "Spurs", 1, 1),
        _match("2026-11-15", "Liverpool", "Arsenal", 0, 2),
    ]
    out = analysis.charts({"home": "Arsenal", "away": "Chelsea", "matches": matches})
    ars = out["form_last_10"]["Arsenal"]
    assert len(ars["last_10"]) == 3
    assert ars["last_10"][0]["xg_for"] == pytest.approx(1.8)
    assert ars["last_10"][1]["xg_for"] is None  # no real xG on that game
    assert ars["goals_for_per_game"] == pytest.approx(1.67, abs=0.01)
    assert out["accuracy"]["losses_shown"] is True
    assert out["accuracy"]["total_graded"] == 10


# ---------------------------------------------------------------- E3. H2H
def test_head_to_head_last_five_with_venue_and_missing():
    matches = [
        _match("2026-01-01", "Arsenal", "Chelsea", 2, 0, missing_players={"home": ["Saka"]}),
        _match("2025-08-01", "Chelsea", "Arsenal", 1, 1),
        _match("2025-03-01", "Arsenal", "Chelsea", 3, 1),
        _match("2024-12-01", "Chelsea", "Arsenal", 0, 2),
        _match("2024-09-01", "Arsenal", "Chelsea", 1, 0),
        _match("2024-05-01", "Chelsea", "Arsenal", 2, 2),
    ]
    out = analysis.head_to_head("Arsenal", "Chelsea", matches)
    assert out["meetings"] == 5  # oldest dropped
    assert out["home_wins"] == 3 and out["draws"] == 1 and out["away_wins"] == 1
    assert out["games"][0]["venue"] == "Arsenal"
    assert out["games"][0]["missing"] is None
    assert "no missing-player data" in out["games"][0]["missing_note"]
    assert out["games"][4]["missing"] == {"home": ["Saka"]}
    assert analysis.head_to_head("Arsenal", "Chelsea", [])["meetings"] == 0


# ---------------------------------------------------------------- E4. Player to Watch
def test_player_to_watch_picks_top_scorer_and_labels_unknowns():
    players = [
        {"name": "Saka", "team": "Arsenal", "goals": 9, "assists": 5, "games": 12,
         "form": "scored in 3 of last 5", "vs_opponent": {"goals": 2, "games": 3}},
        {"name": "Palmer", "team": "Chelsea", "goals": 7, "assists": 2, "games": 12},
    ]
    out = analysis.player_to_watch({"home": "Arsenal", "away": "Chelsea"}, players)
    assert out["player"]["name"] == "Saka"
    assert "2 goals in 3 games against this opponent" in out["reason"]
    assert analysis.player_to_watch({"home": "Arsenal", "away": "Chelsea"}, [])["player"] is None
    assert analysis.player_to_watch({"home": "Arsenal", "away": "Chelsea"}, players)["player"]["vs_opponent"]["goals"] == 2


# ---------------------------------------------------------------- E5. Streaks
def test_streaks_from_real_results_only():
    matches = [
        _match("2026-11-01", "Arsenal", "Chelsea", 2, 1),
        _match("2026-11-08", "Arsenal", "Spurs", 3, 1),
        _match("2026-11-15", "Liverpool", "Arsenal", 1, 1),
        _match("2026-11-22", "Arsenal", "City", 0, 0),
        _match("2026-11-29", "Arsenal", "United", 2, 2),
        _match("2026-11-02", "Chelsea", "Spurs", 0, 1),
    ]
    out = analysis.streaks(matches)
    ars = next(t for t in out["teams"] if t["team"] == "Arsenal")
    assert ars["unbeaten_streak"] == 5
    assert ars["win_streak"] == 0
    assert ars["btts_streak"] == 1  # 2-2, then 0-0 breaks it
    assert ars["points_last_5"] == 9
    assert ars["hot"] is False
    league = out["leagues"][0]
    assert league["games"] == 6
    assert league["btts_pct"] == pytest.approx(66.7, abs=0.1)
    assert analysis.streaks([])["teams"] == []


# ---------------------------------------------------------------- E6. What moved
def test_what_moved_names_biggest_mover():
    out = analysis.what_moved({"home": "Arsenal", "away": "Chelsea"},
                              (1.6, 1.0), (1.9, 0.8),
                              [{"name": "Star striker out", "delta_home": -0.4, "delta_away": 0.1},
                               {"name": "Rain", "delta_home": -0.1, "delta_away": -0.1}])
    assert out["moved"] == "Star striker out"
    assert "Star striker out" in out["line"]
    assert out["total_move"] == pytest.approx(0.1)
    assert analysis.what_moved({}, None, None, [])["moved"] is None


# ---------------------------------------------------------------- E7. Compare teams
def test_compare_teams_is_labelled_hypothetical():
    history = [
        _match(f"2026-11-{d:02d}", "Arsenal", opp, hg, ag)
        for d, (opp, hg, ag) in enumerate(
            [("Chelsea", 2, 1), ("Spurs", 3, 1), ("City", 1, 1), ("United", 2, 0),
             ("Liverpool", 0, 2), ("Newcastle", 2, 2), ("Villa", 3, 0), ("Brighton", 1, 0)], start=1)
    ] + [
        _match(f"2026-11-{d:02d}", opp, "Chelsea", hg, ag)
        for d, (opp, hg, ag) in enumerate(
            [("Arsenal", 1, 2), ("Spurs", 0, 1), ("City", 2, 2), ("United", 1, 1),
             ("Liverpool", 3, 1), ("Newcastle", 0, 0), ("Villa", 1, 2), ("Brighton", 2, 1)], start=1)
    ]
    out = analysis.compare_teams("Arsenal", "Chelsea", history)
    assert out["hypothetical"] is True
    assert "HYPOTHETICAL" in out["note"]
    assert out["predicted_score"] is not None
    assert out["attack"]["Arsenal"] > out["attack"]["Chelsea"]
    assert out["h2h"]["meetings"] >= 1


# ---------------------------------------------------------------- E8. League profile
def test_league_profile_counts_and_xg_performers():
    matches = [
        _match("2026-11-01", "Arsenal", "Chelsea", 2, 1, xg_home=1.8, xg_away=0.9),
        _match("2026-11-02", "Spurs", "City", 1, 1, xg_home=1.2, xg_away=1.4),
        _match("2026-11-03", "Liverpool", "United", 3, 0, xg_home=2.0, xg_away=0.5),
        _match("2026-11-04", "Arsenal", "Spurs", 0, 0, xg_home=0.7, xg_away=0.6),
        _match("2026-11-05", "Liverpool", "Spurs", 2, 1, xg_home=1.4, xg_away=0.8),
        _match("2026-11-06", "Liverpool", "City", 2, 0, xg_home=1.3, xg_away=0.9),
    ]
    out = analysis.league_profile("Premier League", matches)
    assert out["games"] == 6
    assert out["goals_per_game"] == pytest.approx(2.17, abs=0.01)
    assert out["home_pct"] == pytest.approx(66.7, abs=0.1)
    assert out["draw_pct"] == pytest.approx(33.3, abs=0.1)
    assert out["away_pct"] == 0.0
    assert out["btts_pct"] == 50.0 and out["over25_pct"] == 50.0
    assert out["xg_overperformers"][0]["team"] == "Liverpool"
    assert out["xg_overperformers"][0]["diff"] == pytest.approx(2.3)
    assert analysis.league_profile("Empty League", [])["games"] == 0


# ---------------------------------------------------------------- E9. Team profile
def test_team_profile_home_away_halves_and_top6():
    matches = [
        _match("2026-11-01", "Arsenal", "Chelsea", 2, 1, ht_hg=1, ht_ag=0, corners_home=7, corners_away=3,
               late_home=1, late_away=0),
        _match("2026-11-08", "Arsenal", "Spurs", 1, 1, ht_hg=0, ht_ag=1, corners_home=5, corners_away=6),
        _match("2026-11-15", "Liverpool", "Arsenal", 0, 2, ht_hg=0, ht_ag=1, corners_home=4, corners_away=8,
               late_home=0, late_away=1),
        _match("2026-11-22", "Arsenal", "City", 3, 0, ht_hg=2, ht_ag=0, corners_home=9, corners_away=2),
    ]
    positions = {"Arsenal": 2, "Chelsea": 9, "Spurs": 6, "Liverpool": 1, "City": 3}
    out = analysis.team_profile("Arsenal", matches, positions)
    assert out["games"] == 4
    assert out["attack_per_game"] == pytest.approx(2.0)
    assert out["home"]["for_per_game"] == pytest.approx(2.0)
    assert out["away"]["for_per_game"] == pytest.approx(2.0)
    assert out["first_vs_second_half"]["first_half_for_per_game"] == pytest.approx(1.0)
    assert out["first_vs_second_half"]["second_half_for_per_game"] == pytest.approx(1.0)
    assert out["clean_sheets"] == 2
    assert out["corners_per_game"] == pytest.approx(7.2)  # (7+5+8+9)/4
    assert out["late_goals_for"] == 2
    assert out["vs_top_6"]["wins"] == 2
    # Without half-time data the halves section is absent, not invented.
    plain = analysis.team_profile("Arsenal", [_match("2026-11-01", "Arsenal", "Chelsea", 2, 1)])
    assert plain["first_vs_second_half"] is None
    assert "No half-time data" in plain["half_time_note"]
    assert plain["vs_top_6"] is None


# ---------------------------------------------------------------- E10. Manager
def test_manager_profile_and_no_manager_data():
    matches = [
        _match("2026-11-01", "Arsenal", "Chelsea", 2, 1, manager_home="M. Arteta", lineup_changes=2),
        _match("2026-11-08", "Spurs", "Arsenal", 0, 1, manager_away="M. Arteta", lineup_changes=3),
    ]
    out = analysis.manager_profile("M. Arteta", matches)
    assert out["games"] == 2
    assert out["record"]["wins"] == 2
    assert out["away_style"]["games"] == 1
    assert out["rotation"]["avg_lineup_changes"] == pytest.approx(2.5)
    assert "no manager data" in analysis.manager_profile("Nobody", matches)["note"]


# ---------------------------------------------------------------- E11. Referee & stadium
def test_referee_and_stadium_profiles():
    matches = [
        _match("2026-11-01", "Arsenal", "Chelsea", 2, 1, referee="M. Oliver", penalties=1, cards=5, stadium="Emirates"),
        _match("2026-11-02", "Spurs", "City", 1, 1, referee="M. Oliver", penalties=0, cards=3, stadium="Spurs Stadium"),
        _match("2026-11-03", "Liverpool", "United", 3, 0, referee="A. Taylor", penalties=0, cards=2, stadium="Anfield"),
        _match("2026-11-04", "Arsenal", "Spurs", 2, 0, referee="M. Oliver", penalties=0, cards=4, stadium="Emirates"),
        _match("2026-11-05", "Arsenal", "United", 1, 0, referee="M. Oliver", penalties=0, cards=6, stadium="Emirates"),
    ]
    ref = analysis.referee_profile("M. Oliver", matches)
    assert ref["games"] == 4
    assert ref["penalties_per_game"] == pytest.approx(0.25)
    assert ref["cards_per_game"] == pytest.approx(4.5)
    assert "no referee data" in analysis.referee_profile("Ghost", matches)["note"]
    stad = analysis.stadium_profile("Emirates", matches)
    assert stad["games"] == 3
    assert stad["home_win_pct"] == 100.0
    assert stad["hardest_venues"][0]["stadium"] == "Emirates"
    assert analysis.stadium_profile("Nowhere", matches)["games"] == 0


# ---------------------------------------------------------------- E12. Season probabilities
def test_season_probabilities_simulated_and_stated():
    table = [
        {"team": "Arsenal", "points": 60, "played": 26, "gf": 55, "ga": 22},
        {"team": "City", "points": 58, "played": 26, "gf": 58, "ga": 25},
        {"team": "Liverpool", "points": 50, "played": 26, "gf": 48, "ga": 30},
        {"team": "Chelsea", "points": 30, "played": 26, "gf": 30, "ga": 45},
    ]
    remaining = [{"home": "Arsenal", "away": "City"}, {"home": "Chelsea", "away": "Liverpool"},
                 {"home": "City", "away": "Chelsea"}, {"home": "Liverpool", "away": "Arsenal"}]
    out = analysis.season_probabilities(table, remaining, simulations=1000, seed=7)
    assert out["simulated"] is True
    assert out["simulations"] == 1000
    assert "SIMULATED" in out["note"]
    by_team = {t["team"]: t for t in out["teams"]}
    assert by_team["Arsenal"]["title_pct"] > by_team["Chelsea"]["title_pct"]
    assert by_team["Chelsea"]["relegation_pct"] > by_team["Arsenal"]["relegation_pct"]
    assert all(0 <= t["title_pct"] <= 100 for t in out["teams"])
    # Deterministic with the same seed.
    again = analysis.season_probabilities(table, remaining, simulations=1000, seed=7)
    assert again == out
    assert analysis.season_probabilities([], [])["teams"] == []
    with pytest.raises(ValueError):
        analysis.season_probabilities(table, remaining, simulations=10)


# ---------------------------------------------------------------- E13. Analysis Lab
def test_lab_theories_fixed_list_and_verdicts():
    names = [t["id"] for t in analysis.list_theories()]
    assert "loser_last_week_wins_next" in names
    assert "rain_fewer_goals" in names
    assert len(names) == 6
    # Loser-last-week: Arsenal loses then wins, 12 times, each time against
    # a different opponent (so only Arsenal contributes loss->win pairs).
    matches = []
    opponents = ["Chelsea", "Spurs", "City", "United", "Liverpool", "Newcastle",
                 "Villa", "Brighton", "Brentford", "Fulham", "Forest", "Wolves"]
    day = 1
    for opp in opponents:
        matches.append(_match(f"2026-10-{day:02d}", "Arsenal", opp, 0, 1))
        day += 1
        matches.append(_match(f"2026-10-{day:02d}", "Arsenal", opp, 2, 0))
        day += 1
    out = analysis.test_theory("loser_last_week_wins_next", matches)
    assert out["n"] == 12 and out["hits"] == 12
    assert out["hit_rate"] == 100.0 and out["verdict"] == "supported"
    # Too few games.
    assert analysis.test_theory("loser_last_week_wins_next", matches[:2])["verdict"] == "too few games"
    # Rain theory only counts games with weather data.
    rainy = [_match("2026-11-01", "Arsenal", "Chelsea", 1, 0, weather={"rain_mm": 5.0}),
             _match("2026-11-02", "Spurs", "City", 0, 0, weather={"rain_mm": 0.0})]
    rain_out = analysis.test_theory("rain_fewer_goals", rainy)
    assert rain_out["n"] == 1  # only the rainy game counts
    with pytest.raises(ValueError):
        analysis.test_theory("made_up_theory", matches)


# ---------------------------------------------------------------- E14. Market trends
def _lock(days_ago, league, market_results, odds=None):
    when = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    return {"graded": True, "result_correct": market_results.get("1X2"),
            "kickoff": when, "league": league, "market_results": market_results,
            "odds": odds or {}}


def test_market_trends_from_graded_locks_only():
    locks = [
        _lock(2, "Premier League", {"1X2": True, "btts": True, "over25": False}, {"btts": 1.9, "over25": 2.0}),
        _lock(3, "Premier League", {"1X2": False, "btts": False, "over25": True}, {"btts": 1.9, "over25": 2.0}),
        _lock(40, "Premier League", {"1X2": True, "btts": True}, {"btts": 1.9}),  # outside 30 days
        _lock(5, "La Liga", {"1X2": True, "btts": True}),
    ]
    out = analysis.market_trends(locks, days=30)
    assert out["graded_locks"] == 3
    overall = {m["market"]: m for m in out["overall"]}
    assert overall["btts"]["n"] == 3
    assert overall["btts"]["hit_pct"] == pytest.approx(66.7, abs=0.1)
    assert overall["btts"]["roi_pct"] == pytest.approx(-5.0, abs=0.1)  # 1.9 back on 2 staked
    assert overall["1X2"]["roi_pct"] is None  # no odds recorded for 1X2
    assert "No odds recorded" in overall["1X2"]["roi_note"]
    leagues = {row["league"]: row for row in out["by_league"]}
    assert leagues["La Liga"]["markets"][0]["market"] == "1X2"
    assert analysis.market_trends([], days=30)["graded_locks"] == 0
