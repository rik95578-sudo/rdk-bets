"""Context-learning tests. Network-free.

Storage is monkeypatched to in-memory dicts so no files are written. No
colours or UI are involved anywhere here.
"""

import pytest

from app import context_learn
from app.context_learn import (
    backup_source_status,
    clv_summary,
    congestion_flag,
    coverage_status,
    manager_change_effect,
    record_clv,
    record_event,
    status,
    travel_miles_km,
)


def _patch_store(monkeypatch, store):
    monkeypatch.setattr(context_learn, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(context_learn, "_write", lambda name, value: store.__setitem__(name, value))


# ---------------------------------------------------------------- manager change
def test_manager_refit_within_window():
    for games in (0, 1, 3):
        out = manager_change_effect(games)
        assert out["refit"] is True
        assert out["reason"] == "new manager — re-fit from scratch, old form discounted"


def test_manager_no_refit_after_window():
    out = manager_change_effect(4)
    assert out["refit"] is False
    assert "4 games old" in out["reason"]


def test_manager_unknown_means_no_refit():
    for unknown in (None, "", "soon", -1):
        out = manager_change_effect(unknown)
        assert out == {"refit": False, "reason": "no manager change recorded"}


def test_record_manager_event_and_filter(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    out = record_event("manager_change", "Arsenal", "Arteta replaced", "2026-12-01")
    assert out["recorded"] is True
    assert out["event"] == {"kind": "manager_change", "team": "Arsenal",
                            "detail": "Arteta replaced", "date": "2026-12-01"}
    record_event("transfer_in", "Arsenal", "New striker signed", "2026-12-02")
    assert len(context_learn.manager_events()) == 1
    assert len(context_learn.manager_events("Arsenal")) == 1
    assert context_learn.manager_events("Chelsea") == []


def test_record_event_rejects_bad_kind_and_team(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    assert record_event("sacked", "Arsenal", "x")["recorded"] is False
    assert record_event("manager_change", "   ", "x")["recorded"] is False
    assert store == {}  # nothing was stored


def test_record_event_capped_at_200(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    for i in range(201):
        record_event("transfer_out", f"Team {i}", f"player {i}", "2026-12-01")
    events = store["autolearn_context.json"]["events"]
    assert len(events) == 200
    assert events[0]["team"] == "Team 1"  # oldest dropped
    assert events[-1]["team"] == "Team 200"


# ---------------------------------------------------------------- congestion & travel
def test_congestion_short_rest_flags():
    out = congestion_flag(2, 1, 100)
    assert out["flag"] is True
    assert "2 days of rest" in out["reason"]


def test_congestion_many_games_flags():
    out = congestion_flag(5, 3, 100)
    assert out["flag"] is True
    assert "3 games in the last 7 days" in out["reason"]


def test_congestion_long_travel_flags():
    out = congestion_flag(5, 1, 1500)
    assert out["flag"] is True
    assert "1500 miles of travel" in out["reason"]


def test_congestion_clear_when_all_within_limits():
    out = congestion_flag(5, 1, 100)
    assert out == {"flag": False,
                   "reason": "no congestion: rest, recent games and travel all within limits"}


def test_congestion_missing_inputs_are_no_signal():
    out = congestion_flag(None, None, None)
    assert out["flag"] is False
    assert congestion_flag("soon", "many", "far")["flag"] is False


def test_haversine_london_paris():
    # London (51.5074, -0.1278) to Paris (48.8566, 2.3522): ~343 km.
    km = travel_miles_km(51.5074, -0.1278, 48.8566, 2.3522)
    assert km == pytest.approx(343, abs=20)


def test_haversine_missing_coords_is_zero():
    assert travel_miles_km(None, -0.1278, 48.8566, 2.3522) == 0.0
    assert travel_miles_km(51.5074, None, None, None) == 0.0
    assert travel_miles_km("x", "y", "z", "w") == 0.0


def test_haversine_same_point_is_zero():
    assert travel_miles_km(51.5, -0.12, 51.5, -0.12) == 0.0


# ---------------------------------------------------------------- coverage
def test_coverage_lists_the_hub_sports():
    cov = coverage_status()
    assert cov["football"]["competitions"] == 24
    assert "Premier League" in cov["football"]["leagues"]
    assert "Champions League" in cov["football"]["cups"]
    assert cov["basketball"]["competition"] == "NBA"
    assert cov["american_football"]["competition"] == "NFL"
    assert cov["ice_hockey"]["competition"] == "NHL"
    assert cov["baseball"]["competition"] == "MLB"
    assert cov["tennis"]["competitions"] == ["ATP", "WTA"]
    assert cov["mma"]["competition"] == "UFC"
    assert "boxing" in cov and "cricket" in cov


def test_coverage_is_honest_about_gaps():
    cov = coverage_status()
    assert cov["womens_football"] == "not carried by the free ESPN feed — labelled, not claimed"
    assert cov["lower_leagues"] == "partial — only where the free feed carries them"


# ---------------------------------------------------------------- backup source
def test_backup_primary_mode():
    out = backup_source_status(True)
    assert out["mode"] == "primary"
    assert out["primary"] == "ESPN scoreboard"
    assert out["scores_available"] is True


def test_backup_mode_without_scores():
    out = backup_source_status(False)
    assert out["mode"] == "backup"
    assert out["backup"] == "football-data.org / Sportmonks where available"
    assert out["scores_available"] is False


def test_backup_mode_with_scores_supplied():
    out = backup_source_status(False, backup_scores=True)
    assert out["mode"] == "backup"
    assert out["scores_available"] is True


# ---------------------------------------------------------------- CLV
def test_clv_beat_close_recorded(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    out = record_clv("fx1", "Match winner", "Arsenal", 2.20, 2.00)
    assert out["recorded"] is True
    row = out["row"]
    assert row["beat_close"] is True
    assert row["clv_pct"] == pytest.approx(10.0)
    assert store["autolearn_clv.json"]["rows"][0] == row


def test_clv_lost_close_recorded(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    out = record_clv("fx2", "Match winner", "Chelsea", 1.80, 2.00)
    assert out["row"]["beat_close"] is False
    assert out["row"]["clv_pct"] == pytest.approx(-10.0)


def test_clv_summary_math(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    record_clv("fx1", "Match winner", "Arsenal", 2.20, 2.00)   # beat, +10%
    record_clv("fx2", "Match winner", "Chelsea", 1.80, 2.00)   # lost, -10%
    record_clv("fx3", "Over 2.5", "Over 2.5", 2.10, 2.00)       # beat, +5%
    out = clv_summary()
    assert out["n"] == 3
    assert out["beat_close_pct"] == pytest.approx(66.7)
    assert out["avg_clv_pct"] == pytest.approx(1.67)
    assert out["by_market"]["Match winner"] == {"n": 2, "beat_close_pct": 50.0}
    assert out["by_market"]["Over 2.5"] == {"n": 1, "beat_close_pct": 100.0}


def test_clv_empty_state_claims_nothing(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    assert clv_summary() == {"n": 0, "beat_close_pct": None, "avg_clv_pct": None, "by_market": {}}


def test_clv_bad_prices_refused(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    assert record_clv("fx1", "Match winner", "Arsenal", 0, 2.00)["recorded"] is False
    assert record_clv("fx1", "Match winner", "Arsenal", 2.00, -1)["recorded"] is False
    assert record_clv("fx1", "Match winner", "Arsenal", "n/a", 2.00)["recorded"] is False
    assert record_clv("", "Match winner", "Arsenal", 2.00, 2.00)["recorded"] is False
    assert store == {}


def test_clv_capped_at_1000(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    for i in range(1001):
        record_clv(f"fx{i}", "Match winner", "Arsenal", 2.00, 2.00)
    rows = store["autolearn_clv.json"]["rows"]
    assert len(rows) == 1000
    assert rows[0]["fixture_id"] == "fx1"
    assert rows[-1]["fixture_id"] == "fx1000"


# ---------------------------------------------------------------- status
def test_status_counts_and_sections(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    record_event("manager_change", "Arsenal", "new boss", "2026-12-01")
    record_event("transfer_in", "Arsenal", "striker", "2026-12-02")
    record_clv("fx1", "Match winner", "Arsenal", 2.20, 2.00)
    out = status()
    assert out["manager_events"] == 1
    assert out["clv_n"] == 1
    assert out["coverage"]["womens_football"].startswith("not carried")
    assert out["backup"]["mode"] == "primary"
