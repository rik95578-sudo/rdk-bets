"""Goal-accuracy tests. Network-free.

Covers the xG blend, player/lineup/weather re-pricing, miss learning and
the back-test protocol. Storage is monkeypatched to in-memory dicts so no
files are written. No colours or UI are involved anywhere here.
"""

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest

from app import accuracy, goal_accuracy, superbrain, whatif
from app.goal_accuracy import (
    CAPPED_BANNER,
    CORRECTION_MAX,
    CORRECTION_MIN,
    apply_lambda_correction,
    apply_player_adjustments,
    blend_lambdas,
    blend_models,
    corrected_lambdas,
    league_lambda_correction,
    learn_from_miss,
    reprice_on_lineup,
    update_total_goals_correction,
    weather_adjust,
)
from app.models.goals import GoalModel, fit_goals

ROOT = Path(__file__).resolve().parents[1]


def _load_backtest_goals():
    spec = importlib.util.spec_from_file_location(
        "backtest_goals", ROOT / "scripts" / "backtest_goals.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _patch_superbrain_store(monkeypatch, store):
    monkeypatch.setattr(superbrain, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(superbrain, "_write", lambda name, value: store.__setitem__(name, value))


def _patch_accuracy_store(monkeypatch, store):
    monkeypatch.setattr(accuracy, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(accuracy, "_write", lambda name, value: store.__setitem__(name, value))


# ---------------------------------------------------------------- xG blend
def test_xg_blend_moves_lambda_toward_xg():
    # Goals model says 1.60, xG model says 1.00: w=0.35 must pull the blend
    # toward the xG value, in log space.
    out = blend_lambdas(1.60, 1.00, 1.00, 1.40, xg_known=True)
    assert out["weight"] == pytest.approx(0.35)
    assert out["xg_known"] is True
    assert 1.00 < out["lambda_home"] < 1.60
    assert 1.00 < out["lambda_away"] < 1.40
    import math
    assert out["lambda_home"] == pytest.approx(math.exp(0.65 * math.log(1.60) + 0.35 * math.log(1.00)))


def test_xg_blend_zero_weight_when_missing():
    out = blend_lambdas(1.60, 1.00, None, None, xg_known=False)
    assert out["weight"] == 0.0
    assert out["xg_known"] is False
    assert out["label"] == "goals-only, no xG"
    assert out["lambda_home"] == pytest.approx(1.60)
    assert out["lambda_away"] == pytest.approx(1.00)
    # xG known for one team only is still goals-only — never invent xG.
    partial = blend_lambdas(1.60, 1.00, 1.20, None, xg_known=True)
    assert partial["weight"] == 0.0
    assert partial["label"] == "goals-only, no xG"


def test_xg_model_fits_on_floats():
    # A small synthetic xG corpus fits through the same Maher path.
    rows = []
    teams = ["Alpha", "Beta", "Gamma", "Delta"]
    day = date(2025, 1, 1)
    for i in range(30):
        h, a = teams[i % 4], teams[(i + 1) % 4]
        rows.append((day + timedelta(days=i), h, a, 1.4 + (i % 3) * 0.2, 1.1 + (i % 2) * 0.3))
    model = goal_accuracy.fit_xg_model(rows)
    assert isinstance(model, GoalModel)
    lam_h, lam_a = model.lambdas("Alpha", "Beta")
    assert lam_h > 0 and lam_a > 0
    blended = blend_models(model, model, "Alpha", "Beta")
    assert blended["lambda_home"] == pytest.approx(lam_h)
    assert blended["xg_known"] is True


# ---------------------------------------------------------------- players
def test_striker_out_scales_own_lambda():
    out = apply_player_adjustments(1.80, 1.10, [{"rule": "striker_out", "team": "home"}])
    assert out["lambda_home"] == pytest.approx(1.80 * 0.80)
    assert out["lambda_away"] == pytest.approx(1.10)
    assert out["applied"][0]["applied"] is True


def test_goalkeeper_out_scales_opponent_lambda():
    out = apply_player_adjustments(1.80, 1.10, [{"rule": "goalkeeper_out", "team": "home"}])
    assert out["lambda_home"] == pytest.approx(1.80)
    assert out["lambda_away"] == pytest.approx(1.10 * 1.20)
    away = apply_player_adjustments(1.80, 1.10, [{"rule": "goalkeeper_out", "team": "away"}])
    assert away["lambda_home"] == pytest.approx(1.80 * 1.20)


def test_unknown_player_rule_is_reported_not_applied():
    out = apply_player_adjustments(1.80, 1.10, [{"rule": "no_such_rule", "team": "home"}])
    assert out["lambda_home"] == pytest.approx(1.80)
    assert out["applied"][0]["applied"] is False


def test_whatif_imports_the_same_rules():
    # One canonical copy: whatif.RULES is goal_accuracy.RULES.
    assert whatif.RULES is goal_accuracy.RULES
    assert set(whatif.RULES) == {"striker_out", "defender_out", "goalkeeper_out",
                                 "midfielder_out", "returning_star", "heavy_rain",
                                 "strong_wind", "red_card_60"}
    out = whatif.what_if(1.80, 1.10, -0.1, [{"change": "striker_out", "team": "home"}])
    assert out["after"]["lambda_home"] == pytest.approx(1.44, abs=0.01)


# ---------------------------------------------------------------- lineups
def test_lineup_star_in_xi_no_change():
    out = reprice_on_lineup(1.80, 1.10, -0.1,
                            ["Star Striker", "Keeper One"], ["Other Star", "Keeper Two"],
                            stars={"home": "Star Striker", "away": "Other Star"},
                            keepers={"home": "Keeper One", "away": "Keeper Two"})
    assert out["capped"] is False
    assert out["banner"] is None
    assert out["lambda_home"] == pytest.approx(1.80)
    assert out["lambda_away"] == pytest.approx(1.10)
    assert out["applied"] == []


def test_lineup_star_out_applies_striker_rule():
    out = reprice_on_lineup(1.80, 1.10, -0.1,
                            ["Somebody Else", "Keeper One"], ["Other Star", "Keeper Two"],
                            stars={"home": "Star Striker", "away": "Other Star"},
                            keepers={"home": "Keeper One", "away": "Keeper Two"})
    assert out["capped"] is False
    assert out["lambda_home"] == pytest.approx(1.80 * 0.80)
    assert out["lambda_away"] == pytest.approx(1.10)
    assert any(a["rule"] == "striker_out" for a in out["applied"])


def test_lineup_keeper_out_applies_goalkeeper_rule():
    out = reprice_on_lineup(1.80, 1.10, -0.1,
                            ["Star Striker", "Reserve Keeper"], ["Other Star", "Keeper Two"],
                            stars={"home": "Star Striker"},
                            keepers={"home": "Keeper One", "away": "Keeper Two"})
    assert out["lambda_away"] == pytest.approx(1.10 * 1.20)


def test_lineup_unknown_is_capped_with_banner():
    out = reprice_on_lineup(1.80, 1.10, -0.1, None, ["A", "B"],
                            stars={"home": "Star Striker"})
    assert out["capped"] is True
    assert out["banner"] == CAPPED_BANNER
    assert out["lambda_home"] == pytest.approx(1.80)
    assert out["lambda_away"] == pytest.approx(1.10)


# ---------------------------------------------------------------- weather
def test_weather_rain_and_wind_factors():
    rain = weather_adjust(1.80, 1.10, 8.0, 10.0)
    assert rain["lambda_home"] == pytest.approx(1.80 * 0.92)
    assert rain["lambda_away"] == pytest.approx(1.10 * 0.92)
    wind = weather_adjust(1.80, 1.10, 0.0, 55.0)
    assert wind["lambda_home"] == pytest.approx(1.80 * 0.95)
    both = weather_adjust(1.80, 1.10, 8.0, 55.0)
    assert both["lambda_home"] == pytest.approx(1.80 * 0.92 * 0.95)
    below = weather_adjust(1.80, 1.10, 2.0, 20.0)
    assert below["lambda_home"] == pytest.approx(1.80)


def test_weather_none_is_no_change():
    out = weather_adjust(1.80, 1.10, None, None)
    assert out["lambda_home"] == pytest.approx(1.80)
    assert out["lambda_away"] == pytest.approx(1.10)
    assert out["label"] == "weather unknown, no adjustment"


# ---------------------------------------------------------------- miss learning
def test_correction_moves_and_clamps():
    assert update_total_goals_correction(1.0, "tooFewGoals") == pytest.approx(0.99)
    assert update_total_goals_correction(1.0, "tooManyGoals") == pytest.approx(1.01)
    assert update_total_goals_correction(1.0, "wrongWinner") == pytest.approx(1.0)
    low = 1.0
    for _ in range(20):
        low = update_total_goals_correction(low, "tooFewGoals")
    assert low == pytest.approx(CORRECTION_MIN)
    high = 1.0
    for _ in range(20):
        high = update_total_goals_correction(high, "tooManyGoals")
    assert high == pytest.approx(CORRECTION_MAX)
    # The divisor semantics: a lower correction lifts future lambdas.
    assert apply_lambda_correction(1.80, 1.10, 0.99)[0] > 1.80
    assert apply_lambda_correction(1.80, 1.10, 1.01)[0] < 1.80


def test_learn_from_miss_too_few_goals_lowers_correction(monkeypatch):
    store: dict = {}
    _patch_superbrain_store(monkeypatch, store)
    _patch_accuracy_store(monkeypatch, store)
    # Predicted 1-0, actual 1-2: right winner missed is wrongWinner; use a
    # too-few-goals case: predicted 0-0, actual 2-1 (draw predicted, home won
    # is wrongWinner too) — so use predicted 1-0, actual 3-0: same winner,
    # predicted total 1 < actual total 3 -> tooFewGoals.
    out = learn_from_miss("La Liga", "1-0", "3-0", predicted_lambda=2.0,
                          fixture_id="fx1", result_correct=True, exact_correct=False)
    assert out["reason"] == "tooFewGoals"
    assert out["correction"] == pytest.approx(0.99)
    assert out["miss_counts"] == {"tooFewGoals": 1}
    assert out["lesson_recorded"] is True
    assert league_lambda_correction("La Liga") == pytest.approx(0.99)
    assert corrected_lambdas(1.80, 1.10, "La Liga")[0] == pytest.approx(1.80 / 0.99)


def test_learn_from_miss_exact_changes_nothing(monkeypatch):
    store: dict = {}
    _patch_superbrain_store(monkeypatch, store)
    _patch_accuracy_store(monkeypatch, store)
    out = learn_from_miss("La Liga", "2-1", "2-1", predicted_lambda=2.5,
                          fixture_id="fx1", result_correct=True, exact_correct=True)
    assert out["reason"] == "exact"
    assert out["lesson_recorded"] is False
    assert out["correction"] == pytest.approx(1.0)
    assert store.get(accuracy.LESSONS_FILE, []) == []


def test_learn_from_miss_goal_bias_is_cumulative(monkeypatch):
    store: dict = {}
    _patch_superbrain_store(monkeypatch, store)
    _patch_accuracy_store(monkeypatch, store)
    learn_from_miss("La Liga", "1-0", "3-0", predicted_lambda=2.0, fixture_id="fx1",
                    result_correct=True, exact_correct=False)
    out = learn_from_miss("La Liga", "0-0", "1-1", predicted_lambda=2.0, fixture_id="fx2",
                          result_correct=True, exact_correct=False)
    # Biases: (3-2)=+1.0 and (2-2)=0.0 -> mean +0.5.
    assert out["goal_bias"] == pytest.approx(0.5)


def test_superbrain_team_rates_and_real_goal_bias(monkeypatch):
    store: dict = {}
    _patch_superbrain_store(monkeypatch, store)
    out = superbrain.learn_from_game("La Liga", "Sevilla", "Málaga", "1-0", "2-1",
                                     predicted_lambda=2.5, played="2026-01-01")
    assert out["goal_bias"] == pytest.approx(0.5)  # actual 3 - predicted 2.5
    rates = out["team_rates"]["Sevilla"]
    assert rates["home_gf_per_game"] == pytest.approx(2.0)
    assert rates["home_ga_per_game"] == pytest.approx(1.0)
    out2 = superbrain.learn_from_game("La Liga", "Sevilla", "Málaga", "1-0", "1-1",
                                      predicted_lambda=3.0, played="2026-01-02")
    # Biases: +0.5 and (2-3)=-1.0 -> mean -0.25.
    assert out2["goal_bias"] == pytest.approx(-0.25)
    assert superbrain.team_home_away_rates("La Liga")["Málaga"]["away_gf_per_game"] == pytest.approx(1.0)


# ---------------------------------------------------------------- grading wiring
class _FakeSport:
    id = "football"

    def __init__(self, matches):
        self.matches = matches

    def snapshot(self):
        return {"football": self}


class _FakeHub:
    def __init__(self, matches):
        self._matches = matches

    def snapshot(self):
        return {"football": _FakeSport(self._matches)}


def test_grade_passes_locked_lambdas_and_learns(monkeypatch):
    acc_store: dict = {}
    brain_store: dict = {}
    _patch_accuracy_store(monkeypatch, acc_store)
    _patch_superbrain_store(monkeypatch, brain_store)
    captured = {}

    def _fake_learn(league, home, away, predicted, actual, **kwargs):
        captured.update(kwargs)
        return {"refit": False}

    monkeypatch.setattr(superbrain, "learn_from_game", _fake_learn)
    lock = {"fixture_id": "fx1", "sport": "football", "league": "La Liga",
            "home": "Sevilla", "away": "Málaga", "kickoff": "2026-01-01T12:00:00+00:00",
            "predicted_score": "1-0", "pick": "home", "confidence": 65,
            "probs": {"lambda_home": 1.6, "lambda_away": 1.0}, "markets": {},
            "locked_at": "2026-01-01T10:00:00+00:00",
            "graded": False, "result_correct": None, "exact_correct": None,
            "actual_score": None, "market_results": {}}
    acc_store[accuracy.LOCKS_FILE] = {"fx1": lock}
    hub = _FakeHub([{"date": "2026-01-01", "home": "Sevilla", "away": "Málaga",
                     "hg": 3, "ag": 0}])
    assert accuracy.grade_finished(hub) == 1
    # The locked lambdas (1.6 + 1.0) reach the Super Brain as a real total.
    assert captured.get("predicted_lambda") == pytest.approx(2.6)
    # Miss learning ran: predicted 1-0 vs actual 3-0 is tooFewGoals.
    entry = brain_store[superbrain.STATE_FILE]["leagues"]["La Liga"]
    assert entry["miss_counts"] == {"tooFewGoals": 1}
    assert entry["correction"] == pytest.approx(0.99)
    lessons = acc_store.get(accuracy.LESSONS_FILE, [])
    assert len(lessons) == 1 and lessons[0]["reason"] == "tooFewGoals"


def test_predicted_lambda_total_is_none_without_lambdas():
    assert accuracy._predicted_lambda_total({"probs": {}}) is None
    assert accuracy._predicted_lambda_total({"probs": {"home": 0.5}}) is None
    assert accuracy._predicted_lambda_total(
        {"probs": {"lambda_home": 1.6, "lambda_away": 1.0}}) == pytest.approx(2.6)


# ---------------------------------------------------------------- back-test protocol
def test_backtest_split_is_strictly_by_date():
    bt = _load_backtest_goals()
    rows = [{"date": date(2025, 7, 31), "competition": "E0"},
            {"date": date(2025, 8, 1), "competition": "E0"},
            {"date": date(2026, 6, 14), "competition": "E0"},
            {"date": date(2026, 6, 15), "competition": "E0"}]
    train, test = bt.split_league(rows)
    assert len(train) == 1 and train[0]["date"] == date(2025, 7, 31)
    assert len(test) == 2
    assert all(t["date"] >= date(2025, 8, 1) for t in test)
    assert all(t["date"] < date(2026, 6, 15) for t in test)


def test_backtest_refit_never_sees_future_games():
    bt = _load_backtest_goals()
    rows = [{"date": date(2025, 7, 1)}, {"date": date(2025, 8, 15)},
            {"date": date(2025, 9, 1)}, {"date": date(2025, 10, 1)}]
    block = bt.block_start_for(date(2025, 9, 10))
    assert block == date(2025, 8, 31)
    usable = bt.refit_training_rows(rows, block)
    assert all(r["date"] < block for r in usable)
    assert len(usable) == 2  # only the July and mid-August games
    # Blocks advance in 30-day steps from the cutoff.
    assert bt.block_start_for(date(2025, 8, 1)) == date(2025, 8, 1)
    assert bt.block_start_for(date(2025, 8, 30)) == date(2025, 8, 1)
    assert bt.block_start_for(date(2025, 8, 31)) == date(2025, 8, 31)
