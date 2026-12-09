"""Original features: What-If Lab, Game DNA + Time Machine, Oracle Score.
Network-free, pure functions only (plus the gamedna storage round-trip).
"""

import pytest

from app import gamedna, oracle, whatif


# ---------------------------------------------------------------- What-If Lab
def test_whatif_striker_out_moves_lambda_and_probs():
    base = whatif.what_if(1.84, 1.01, -0.111, [])
    assert base["deltas"] == {}
    out = whatif.what_if(1.84, 1.01, -0.111, [{"change": "striker_out", "team": "home"}])
    assert out["after"]["lambda_home"] == pytest.approx(1.84 * 0.80, abs=0.01)
    assert out["after"]["lambda_away"] == pytest.approx(1.01, abs=0.01)
    assert out["deltas"]["home"] < 0  # home win probability falls
    assert out["changes"][0]["applied"] is True
    assert "1.84" in out["changes"][0]["lambda_home"]


def test_whatif_rain_and_red_card_and_unknown():
    out = whatif.what_if(2.0, 1.5, -0.1, [
        {"change": "heavy_rain", "team": "home"},
        {"change": "red_card_60", "team": "away"},
        {"change": "teleport_the_ball", "team": "home"},
    ])
    assert out["after"]["lambda_home"] == pytest.approx(2.0 * 0.92, abs=0.01)
    assert out["after"]["lambda_away"] == pytest.approx(1.5 * 0.92 * 0.92, abs=0.01)
    assert out["changes"][2]["applied"] is False
    assert out["deltas"]["over25"] < 0  # rain + red card = fewer goals


# ---------------------------------------------------------------- Game DNA + Time Machine
def test_dna_fingerprint_is_stable_and_visual():
    signals = {"lambda_home": 1.9, "lambda_away": 0.9, "form_gap": 4, "xg_gap": 0.6,
               "sharp_gap": 0.1, "weather": 0.8, "motivation": 0.7, "home_advantage": 0.6,
               "btts": 0.55, "over25": 0.54, "top_score_prob": 0.12, "confidence": 0.65}
    a = gamedna.fingerprint(signals)
    b = gamedna.fingerprint(signals)
    assert a["code"] == b["code"] and len(a["bar"]) == 12
    assert a["missing"] == []  # every strand supplied
    thin = gamedna.fingerprint({"lambda_home": 1.5})
    assert len(thin["missing"]) == 11 and thin["strands"]["lambda_away"] == 0.5
    assert gamedna.dna_similarity(a, b) == 1.0
    assert gamedna.dna_similarity(a, thin) < 1.0


def test_time_machine_records_and_rewinds(monkeypatch):
    store = {}

    class FakeStorage:
        def read(self, name, default):
            return store.get(name, default)

        def write(self, name, value):
            store[name] = value

    monkeypatch.setattr(gamedna, "storage", FakeStorage())
    gamedna.record_snapshot("fx9", "Arsenal", "Chelsea", "lock",
                            {"home": 0.55, "draw": 0.25, "away": 0.20}, "locked before kick-off",
                            {"lambda_home": 1.8, "lambda_away": 1.0})
    gamedna.record_snapshot("fx9", "Arsenal", "Chelsea", "odds_move",
                            {"home": 0.62, "draw": 0.22, "away": 0.16}, "sharp money moved home price")
    out = gamedna.timeline("fx9")
    assert len(out["timeline"]) == 2
    assert out["moves"] and out["moves"][0]["market"] == "home" and out["moves"][0]["delta"] == pytest.approx(0.07)
    assert gamedna.timeline("nope")["timeline"] == []


# ---------------------------------------------------------------- Oracle Score
def test_oracle_score_with_proof_is_high_and_explained():
    out = oracle.oracle_score(0.68, league_result_pct=78.0, graded_n=40,
                              ensemble_spread=0.05, signals_known=16, signals_total=20, edge=0.08)
    assert 60 <= out["oracle_score"] <= 100
    assert "Oracle is" in out["sentence"]
    assert out["why_not_higher"].startswith("Why not higher:")
    assert out["ingredients"]["proof"] == pytest.approx(0.78)


def test_oracle_score_with_no_proof_stays_mid():
    out = oracle.oracle_score(0.55, graded_n=0, ensemble_spread=0.3,
                              signals_known=4, signals_total=20, edge=None)
    assert out["oracle_score"] < 60
    assert "not proved" in out["why_not_higher"] or "missing" in out["why_not_higher"]
    assert "No graded history" in out["proof_source"]


def test_oracle_never_claims_a_guarantee():
    out = oracle.oracle_score(0.95, league_result_pct=95.0, graded_n=100,
                              ensemble_spread=0.0, signals_known=20, signals_total=20, edge=0.2)
    assert out["oracle_score"] <= 100
    assert "guarantee" in out["note"].lower() or "never a guarantee" in out["note"]
