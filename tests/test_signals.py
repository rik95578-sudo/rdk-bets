"""Tests for app.signals — the self-learning signals module.

Pure functions, network-free. Covers every rule (xG blend, lineup
multipliers, odds edge/sharp agreement, weather, referee strictness,
player rates, set pieces), every missing-data path, apply_signals
(including its missing list), and status(). No colours or UI involved.
"""

import pytest

from app import signals
from app.signals import (
    CAPPED_BANNER,
    apply_signals,
    lineup_signal,
    odds_signal,
    player_signal,
    referee_signal,
    setpiece_signal,
    status,
    weather_signal,
    xg_signal,
)


# ------------------------------------------------------------------ xG
def test_xg_known_both_teams_weight_035():
    out = xg_signal(1.8, 1.2, "PitchAPI")
    assert out["known"] is True
    assert out["value"] == pytest.approx(0.35)
    assert out["weight"] == pytest.approx(0.35)
    assert out["source"] == "PitchAPI"


def test_xg_missing_one_team_is_goals_only():
    out = xg_signal(1.8, None, "PitchAPI")
    assert out["known"] is False
    assert out["value"] is None
    assert out["weight"] == 0.0
    assert out["label"] == "goals-only, no xG"


def test_xg_both_missing_is_goals_only():
    out = xg_signal(None, None, "PitchAPI")
    assert out["known"] is False
    assert out["label"] == "goals-only, no xG"


def test_xg_never_raises_on_garbage():
    out = xg_signal("nonsense", object(), None)
    assert out["known"] is False


# ------------------------------------------------------------------ lineups
def test_lineup_star_out_home_cuts_home_lambda():
    out = lineup_signal(star_out=True, known=True, team="home")
    assert out["known"] is True
    assert out["capped"] is False
    assert out["banner"] is None
    assert out["value"]["home"] == pytest.approx(0.80)
    assert out["value"]["away"] == pytest.approx(1.0)


def test_lineup_keeper_out_away_lifts_home_lambda():
    out = lineup_signal(keeper_out=True, known=True, team="away")
    assert out["value"]["home"] == pytest.approx(1.20)
    assert out["value"]["away"] == pytest.approx(1.0)


def test_lineup_returning_star_lifts_own_lambda():
    out = lineup_signal(star_returning=True, known=True, team="home")
    assert out["value"]["home"] == pytest.approx(1.08)
    assert out["value"]["away"] == pytest.approx(1.0)


def test_lineup_star_out_and_keeper_out_stack():
    out = lineup_signal(star_out=True, keeper_out=True, known=True, team="home")
    assert out["value"]["home"] == pytest.approx(0.80)
    assert out["value"]["away"] == pytest.approx(1.20)


def test_lineup_unknown_is_capped_with_banner():
    out = lineup_signal(star_out=True, known=False)
    assert out["known"] is False
    assert out["value"] is None
    assert out["capped"] is True
    assert out["banner"] == CAPPED_BANNER
    assert out["banner"] == "[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]"


def test_lineup_known_no_changes_is_neutral():
    out = lineup_signal(known=True, team="away")
    assert out["known"] is True
    assert out["value"] == {"home": 1.0, "away": 1.0}
    assert out["capped"] is False


# ------------------------------------------------------------------ odds
def test_odds_edge_only_with_real_book_price():
    out = odds_signal(2.10, 0.55, 0.52)
    assert out["known"] is True
    assert out["edge"] == pytest.approx(0.55 * 2.10 - 1.0)
    assert out["sharp_agrees"] is True
    assert "edge" in out["clv_note"]


def test_odds_no_book_price_means_no_edge():
    out = odds_signal(None, 0.55, 0.52)
    assert out["edge"] is None
    assert out["value"] is None
    assert out["known"] is False
    assert "No book price" in out["clv_note"]


def test_odds_sharp_disagrees_when_far_apart():
    out = odds_signal(2.00, 0.60, 0.40)
    assert out["sharp_agrees"] is False
    assert "disagrees" in out["clv_note"]


def test_odds_sharp_unknown_without_pinnacle():
    out = odds_signal(2.00, 0.60, None)
    assert out["sharp_agrees"] is None
    assert out["edge"] == pytest.approx(0.20)


def test_odds_never_raises_on_garbage():
    out = odds_signal("junk", None, object())
    assert out["edge"] is None
    assert out["sharp_agrees"] is None


# ------------------------------------------------------------------ weather
def test_weather_heavy_rain_cuts_both():
    out = weather_signal(6.0, 10.0)
    assert out["known"] is True
    assert out["value"] == pytest.approx(0.92)
    assert out["multiplier"] == pytest.approx(0.92)


def test_weather_strong_wind_only():
    out = weather_signal(0.0, 45.0)
    assert out["value"] == pytest.approx(0.95)


def test_weather_rain_and_wind_stack():
    out = weather_signal(8.0, 50.0)
    assert out["value"] == pytest.approx(0.92 * 0.95)


def test_weather_below_thresholds_is_neutral_but_known():
    out = weather_signal(2.0, 20.0)
    assert out["known"] is True
    assert out["value"] == pytest.approx(1.0)


def test_weather_both_missing_is_unknown():
    out = weather_signal(None, None)
    assert out["known"] is False
    assert out["value"] is None


def test_weather_one_input_known_is_known():
    out = weather_signal(None, 45.0)
    assert out["known"] is True
    assert out["value"] == pytest.approx(0.95)


# ------------------------------------------------------------------ referee
def test_referee_strictness_from_cards():
    out = referee_signal("M. Oliver", 5.4, 0.3, 25)
    assert out["known"] is True
    assert out["strictness"] == pytest.approx(5.4 / 4.5)
    assert out["value"] == pytest.approx(5.4 / 4.5)


def test_referee_strictness_clamped_high():
    out = referee_signal("X", 9.0, 0.5, 40)
    assert out["strictness"] == pytest.approx(1.5)


def test_referee_strictness_clamped_low():
    out = referee_signal("X", 1.0, 0.1, 40)
    assert out["strictness"] == pytest.approx(0.5)


def test_referee_too_little_history_is_unknown():
    out = referee_signal("New Ref", 5.4, 0.3, 9)
    assert out["known"] is False
    assert out["strictness"] is None


def test_referee_no_cards_is_unknown():
    out = referee_signal("X", None, 0.3, 50)
    assert out["known"] is False


# ------------------------------------------------------------------ players
def test_player_known_with_enough_games():
    out = player_signal("Haaland", "striker", 0.9, 0.2, 5, 0, 20)
    assert out["known"] is True
    assert out["scorer_rate"] == pytest.approx(0.9)
    assert out["role"] == "striker"


def test_player_too_few_games_is_unknown():
    out = player_signal("Rookie", "striker", 1.5, 0.0, 0, 0, 4)
    assert out["known"] is False
    assert out["scorer_rate"] is None


def test_player_no_goals_rate_is_unknown():
    out = player_signal("X", "midfielder", None, 0.3, 0, 2, 30)
    assert out["known"] is False


# ------------------------------------------------------------------ set pieces
def test_setpiece_corners_per_game():
    out = setpiece_signal(120, 90, 12, 20)
    assert out["known"] is True
    assert out["corners_per_game"] == pytest.approx(6.0)
    # True share needs total team goals, which is not supplied — never guessed.
    assert out["setpiece_share"] is None


def test_setpiece_too_few_games_is_unknown():
    out = setpiece_signal(30, 20, 3, 4)
    assert out["known"] is False
    assert out["corners_per_game"] is None


def test_setpiece_no_corners_is_unknown():
    out = setpiece_signal(None, 90, 12, 20)
    assert out["known"] is False


# ------------------------------------------------------------------ apply_signals
def _all_signals():
    return {
        "xg": xg_signal(1.8, 1.2, "PitchAPI"),
        "lineup": lineup_signal(star_out=True, known=True, team="home"),
        "odds": odds_signal(2.10, 0.55, 0.52),
        "weather": weather_signal(6.0, 10.0),
        "referee": referee_signal("M. Oliver", 5.4, 0.3, 25),
        "players": player_signal("Haaland", "striker", 0.9, 0.2, 5, 0, 20),
        "setpieces": setpiece_signal(120, 90, 12, 20),
    }


def test_apply_signals_applies_known_lineup_and_weather():
    out = apply_signals(1.5, 1.0, _all_signals())
    # home: 1.5 x0.80 (star out) x0.92 (rain) ; away: 1.0 x0.92 (rain)
    assert out["lam_h"] == pytest.approx(1.5 * 0.80 * 0.92)
    assert out["lam_a"] == pytest.approx(1.0 * 0.92)
    assert out["missing"] == []
    names = [m["signal"] for m in out["moves"]]
    assert names == ["xg", "lineup", "odds", "weather", "referee", "players", "setpieces"]
    lineup_move = next(m for m in out["moves"] if m["signal"] == "lineup")
    assert lineup_move["delta"] < 0
    assert "0.80" in lineup_move["reason"]


def test_apply_signals_lists_missing_signals():
    sigs = _all_signals()
    sigs["lineup"] = lineup_signal(known=False)
    sigs["weather"] = weather_signal(None, None)
    sigs["odds"] = odds_signal(None, 0.55, None)
    del sigs["players"]
    out = apply_signals(1.5, 1.0, sigs)
    assert set(out["missing"]) == {"lineup", "weather", "odds", "players"}
    # Known signals still applied / recorded; lambdas unchanged by the missing ones.
    assert out["lam_h"] == pytest.approx(1.5)
    assert out["lam_a"] == pytest.approx(1.0)


def test_apply_signals_all_missing_leaves_lambdas_unchanged():
    out = apply_signals(1.5, 1.0, {})
    assert out["lam_h"] == pytest.approx(1.5)
    assert out["lam_a"] == pytest.approx(1.0)
    assert out["moves"] == []
    assert out["missing"] == ["xg", "lineup", "odds", "weather", "referee", "players", "setpieces"]


def test_apply_signals_informational_signals_do_not_move_lambdas():
    sigs = {
        "odds": odds_signal(2.10, 0.55, 0.52),
        "referee": referee_signal("M. Oliver", 5.4, 0.3, 25),
        "players": player_signal("Haaland", "striker", 0.9, 0.2, 5, 0, 20),
        "setpieces": setpiece_signal(120, 90, 12, 20),
        "xg": xg_signal(1.8, 1.2, "PitchAPI"),
    }
    out = apply_signals(1.5, 1.0, sigs)
    assert out["lam_h"] == pytest.approx(1.5)
    assert out["lam_a"] == pytest.approx(1.0)
    assert all(m["delta"] == 0.0 for m in out["moves"])
    assert set(out["missing"]) == {"lineup", "weather"}


def test_apply_signals_never_raises_on_garbage():
    out = apply_signals(1.5, 1.0, {"lineup": "not a dict", "weather": None})
    assert out["lam_h"] == pytest.approx(1.5)
    assert "lineup" in out["missing"]
    assert "weather" in out["missing"]
    out2 = apply_signals("bad", "bad", None)
    assert out2["missing"] == ["xg", "lineup", "odds", "weather", "referee", "players", "setpieces"]


# ------------------------------------------------------------------ status
def test_status_covers_all_seven_signals_with_sources():
    st = status()
    assert set(st) == {"xg", "lineups", "odds", "weather", "referee", "players", "setpieces"}
    for name, entry in st.items():
        assert entry["known"] is True
        assert isinstance(entry["source"], str) and entry["source"]
        assert "per fixture" in entry["source"]
    assert "PitchAPI" in st["xg"]["source"]
    assert "API-Football" in st["lineups"]["source"]
    assert "Odds API" in st["odds"]["source"]
    assert "Open-Meteo" in st["weather"]["source"]
