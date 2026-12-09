"""ZEUS / accuracy / Safe Acca tests. Network-free.

These use synthetic matrices and the existing ``fit_goals`` fixtures only.
Storage is monkeypatched to in-memory dicts so no files are written.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app import accuracy, superbrain, zeus
from app.safe_acca import safe_acca


# ---------------------------------------------------------------- ZEUS
def test_zeus_top3_sums_and_fair_odds():
    out = zeus.zeus_forecast("Sevilla", "Málaga", "La Liga", "2026-12-07T20:00:00Z",
                             1.84, 1.01, -0.111)
    assert len(out["top_scores"]) == 3
    assert sum(s["prob"] for s in out["top_scores"]) <= 1.0
    for row in out["top_scores"]:
        assert row["fair_odds"] == pytest.approx(1 / row["prob"], rel=0.02)
    assert out["lambda_home"] == pytest.approx(1.84)
    assert out["total_projected_goals"] == pytest.approx(2.85)


def test_zeus_strict_pass_below_3_5pct():
    # No book prices at all: no edge can be proved.
    out = zeus.zeus_forecast("Sevilla", "Málaga", "La Liga", "2026-12-07T20:00:00Z",
                             1.84, 1.01, -0.111)
    assert out["verdict"]["is_pass"] is True
    assert out["verdict"]["primary_play"] is None
    assert out["verdict"]["kelly_units"] == 0.0
    assert out["verdict"]["sprinkle_units"] == 0.15


def test_zeus_capped_when_lineups_missing():
    out = zeus.zeus_forecast("Sevilla", "Málaga", "La Liga", "2026-12-07T20:00:00Z",
                             1.84, 1.01, -0.111, lineup_known=False, xg_known=False)
    assert out["capped"] is True
    assert out["cap_banner"] == "[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]"
    known = zeus.zeus_forecast("Sevilla", "Málaga", "La Liga", "2026-12-07T20:00:00Z",
                               1.84, 1.01, -0.111, lineup_known=True, xg_known=True,
                               xg_source="PitchAPI")
    assert known["capped"] is False
    assert known["cap_banner"] is None


def test_zeus_kelly_capped_at_2_5u():
    # A huge edge on BTTS: book 5.0 against a ~55% model probability.
    out = zeus.zeus_forecast("Sevilla", "Málaga", "La Liga", "2026-12-07T20:00:00Z",
                             1.84, 1.01, -0.111, book={"btts_yes": 5.0},
                             lineup_known=True, xg_known=True)
    assert out["verdict"]["kelly_units"] <= 2.5
    assert zeus.quarter_kelly(0.9, 100.0, cap=2.5) <= 2.5


# ---------------------------------------------------------------- Safe Acca
def _cand(key, prob, fixture_id="fx1"):
    return {"key": key, "probability": prob, "fixture_id": fixture_id,
            "market": key, "selection": key}


def test_safe_acca_never_btts_and_max_2_legs():
    cands = [_cand("btts_y", 0.90, f"btts{i}") for i in range(8)]
    cands += [_cand("o15", 0.80, "fx1"), _cand("1X", 0.78, "fx2"), _cand("X2", 0.77, "fx3")]
    out = safe_acca(cands)
    assert all(leg["key"] != "btts_y" for leg in out["legs"])
    assert len(out["legs"]) <= 2
    assert out["status"] == "safe acca"


def test_safe_acca_min_70pct():
    out = safe_acca([_cand("o15", 0.69, "fx1"), _cand("1X", 0.71, "fx2"), _cand("X2", 0.72, "fx3")])
    assert all(leg["probability"] >= 0.70 for leg in out["legs"])
    assert "fx1" not in [leg["fixture_id"] for leg in out["legs"]]


# ---------------------------------------------------------------- Accuracy: locks
def _patch_store(monkeypatch, store):
    monkeypatch.setattr(accuracy, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(accuracy, "_write", lambda name, value: store.__setitem__(name, value))


def test_lock_is_frozen(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    first = accuracy.lock_prediction("fx1", "football", "La Liga", "Sevilla", "Málaga",
                                     future, "1-0", "home", 65)
    second = accuracy.lock_prediction("fx1", "football", "La Liga", "Sevilla", "Málaga",
                                      future, "2-0", "away", 90)
    assert second == first
    assert second["predicted_score"] == "1-0"
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with pytest.raises(ValueError):
        accuracy.lock_prediction("fx2", "football", "La Liga", "Sevilla", "Málaga",
                                 past, "1-0", "home", 65)


# ---------------------------------------------------------------- Accuracy: grading
class _FakeSport:
    id = "football"

    def __init__(self, matches):
        self.matches = matches
        self.games = []


class _FakeHub:
    def __init__(self, matches):
        self._matches = matches

    def snapshot(self):
        return {"football": _FakeSport(self._matches)}


def _grade_one(monkeypatch, predicted, actual_hg, actual_ag):
    store = {}
    _patch_store(monkeypatch, store)
    monkeypatch.setattr(superbrain, "learn_from_game", lambda *a, **k: {"refit": False})
    monkeypatch.setattr(accuracy, "record_lesson", lambda *a, **k: None)
    lock = {"fixture_id": "fx1", "sport": "football", "league": "La Liga",
            "home": "Sevilla", "away": "Málaga", "kickoff": "2026-01-01T12:00:00+00:00",
            "predicted_score": predicted, "pick": "home", "confidence": 65,
            "probs": {}, "markets": {}, "locked_at": "2026-01-01T10:00:00+00:00",
            "graded": False, "result_correct": None, "exact_correct": None,
            "actual_score": None, "market_results": {}}
    store[accuracy.LOCKS_FILE] = {"fx1": lock}
    hub = _FakeHub([{"date": "2026-01-01", "home": "Sevilla", "away": "Málaga",
                     "hg": actual_hg, "ag": actual_ag}])
    assert accuracy.grade_finished(hub) == 1
    return store[accuracy.LOCKS_FILE]["fx1"]


def test_grade_counts_result_and_exact(monkeypatch):
    exact = _grade_one(monkeypatch, "2-1", 2, 1)
    assert exact["exact_correct"] is True and exact["result_correct"] is True
    wrong = _grade_one(monkeypatch, "2-1", 1, 1)
    assert wrong["exact_correct"] is False and wrong["result_correct"] is False
    right_result = _grade_one(monkeypatch, "2-1", 3, 1)
    assert right_result["exact_correct"] is False and right_result["result_correct"] is True


def test_calibration_bracket_factor():
    factor = accuracy._calibration_factor(73, 78, 10)
    assert factor == pytest.approx(1.07, abs=0.01)
    assert accuracy._calibration_factor(73, 78, 2) == 1.0  # too few games: no scaling
