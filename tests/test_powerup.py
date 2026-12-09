"""HELIX power-up tests: ensemble, SUPER AI Teacher, 100-Check engine,
per-sport brains, live re-pricing, history cache, parallel hub load.
Network-free; storage is monkeypatched to in-memory dicts where used.
"""

import pytest
from fastapi.testclient import TestClient

from app import boxing_brain, check100, ensemble, history_cache, live_reprice, superbrain, superteacher
from app.main import create_app


def _patch_store(monkeypatch, module, store):
    monkeypatch.setattr(module, "storage", _FakeStorage(store))


class _FakeStorage:
    def __init__(self, store):
        self._store = store

    def read(self, name, default):
        return self._store.get(name, default)

    def write(self, name, value):
        self._store[name] = value

    def status(self):
        return {"backend": "test", "configured": False}


# ---------------------------------------------------------------- Ensemble
def test_ensemble_vote_weighted_and_missing_labelled():
    out = ensemble.ensemble_vote({
        "dixon_coles": (0.6, 0.25, 0.15),
        "elo": (0.5, 0.25, 0.25),
    })
    assert out["home"] == pytest.approx(0.6 * 0.14 / 0.22 + 0.5 * 0.08 / 0.22, abs=0.01)
    assert abs(out["home"] + out["draw"] + out["away"] - 1.0) < 0.01
    assert "xg" in out["models_missing"]  # no xG numbers supplied: missing, not guessed
    assert len(out["models_used"]) == 2


def test_ensemble_learn_weights_pauses_weak_model():
    learned = ensemble.learn_weights({
        "dixon_coles": {"n": 30, "correct": 20},
        "momentum": {"n": 25, "correct": 7},  # 28% over 25 games: paused
        "form": {"n": 3, "correct": 1},       # too few: keeps prior
    })
    assert learned["weights"]["momentum"] == 0.0
    assert any(p["model"] == "momentum" for p in learned["paused"])
    assert learned["weights"]["form"] > 0
    assert abs(sum(learned["weights"].values()) - 1.0) < 0.01


# ---------------------------------------------------------------- SUPER AI Teacher
def test_teacher_pauses_weak_model_and_logs(monkeypatch):
    store = {}
    _patch_store(monkeypatch, superteacher, store)
    out = superteacher.teach_from_model_results({
        "walters": {"n": 30, "correct": 7},
        "dixon_coles": {"n": 30, "correct": 19},
    })
    assert out["weights"]["walters"] == 0.0
    assert any(p["model"] == "walters" for p in out["paused"])
    status = superteacher.status()
    assert any(c["kind"] == "pause" and "walters" in c["what"] for c in status["corrections"])


def test_teacher_rechecks_acca_drops_stale_leg(monkeypatch):
    store = {}
    _patch_store(monkeypatch, superteacher, store)
    legs = [{"fixture_id": "fx1", "key": "o15", "probability": 0.80},
            {"fixture_id": "fx2", "key": "1X", "probability": 0.78}]
    cands = [{"fixture_id": "fx1", "key": "o15", "probability": 0.82},
             {"fixture_id": "fx2", "key": "1X", "probability": 0.65}]  # fell under 70%
    out = superteacher.recheck_acca(legs, cands)
    assert [l["fixture_id"] for l in out["kept"]] == ["fx1"]
    assert out["dropped"][0]["fixture_id"] == "fx2"
    assert "70%" in out["dropped"][0]["reason"]


# ---------------------------------------------------------------- 100-Check engine
def test_check100_counts_100_and_verdict():
    ctx = {"home_form": {"results": ["W", "W", "D", "W", "W"], "points": 13, "unbeaten3": True,
                         "scored4of5": True, "momentum_up": True},
           "away_form": {"results": ["L", "L", "D", "L", "W"], "points": 4, "winless3": True,
                         "conceded4of5": True, "momentum_down": True},
           "home_goals_per_game": 2.0, "away_goals_per_game": 1.1,
           "home_conceded_per_game": 0.8, "away_conceded_per_game": 1.8,
           "lambda_home": 1.9, "lambda_away": 0.9, "xg_known": True,
           "xg_home": 1.8, "xg_away": 0.9, "xg_matches_goals": True,
           "btts_rate": 0.6, "over25_rate": 0.55, "top_score_prob": 0.12,
           "not_low_block": True, "btts_last_meeting": True,
           "home_clean_rate": 0.3, "away_clean_rate": 0.2, "goals_sample_ok": True,
           "not_cup_mismatch": True, "scoring_stable": True, "lambda_agrees_xg": True,
           "matrix_priced": True, "split_form": True, "form_not_outlier": True,
           "h2h_n": 5, "home_won_last_h2h": True, "home_h2h_wins": 3, "h2h_draws": 1,
           "h2h_btts2of3": True, "h2h_last_not_blowout": True, "h2h_same_comp": True,
           "h2h_recent": True, "h2h_same_manager": True, "away_no_recent_win_here": True,
           "home_motivated": True, "away_motivated": True, "not_dead_rubber": True,
           "no_bigger_game_next": True, "home_rest_days": 4, "away_rest_days": 4,
           "no_long_travel": True, "no_congestion": True, "kickoff_suits_home": True,
           "derby_noted": True, "manager_stable": True, "table_gap_real": True,
           "schedule_favours_pick": True, "motivation_both_sides": True, "not_third_in_week": True,
           "weather_known": True, "no_heavy_rain": True, "no_strong_wind": True,
           "pitch_known": True, "referee_known": True, "referee_not_card_heavy": True,
           "referee_penalty_noted": True, "book_price_exists": True, "edge": 0.05,
           "sharp_agrees": True, "sharp_not_against": True, "no_bad_drift": True,
           "no_trap": True, "market_model_agree": True}
    out = check100.analyse100("Arsenal", "Chelsea", "Premier League", ctx, top_prob=0.65)
    assert out["total_checks"] == 100
    assert out["passed"] + out["failed"] + out["missing"] == 100
    assert out["verdict"] == "BET"
    assert out["missing"] < 30


def test_check100_missing_data_caps_at_watch():
    out = check100.analyse100("A", "B", "League", {}, top_prob=0.65)
    assert out["missing"] > 30
    assert out["verdict"] == "WATCH"
    out2 = check100.analyse100("A", "B", "League", {}, top_prob=0.65, trap=True)
    assert out2["verdict"] == "TRAP"


# ---------------------------------------------------------------- Per-sport brains
def test_per_sport_brain_learns(monkeypatch):
    store = {}
    _patch_store(monkeypatch, superbrain, store)
    out = superbrain.learn_sport_game("basketball", "Lakers", "Celtics", "Lakers", "Lakers")
    assert out["learned"] is True and out["games"] == 1 and out["hit_pct"] == 100.0
    out2 = superbrain.learn_sport_game("basketball", "Lakers", "Celtics", "Lakers", "Celtics")
    assert out2["games"] == 2 and out2["hit_pct"] == 50.0
    assert superbrain.learn_sport_game("football", "A", "B", "A", "A")["learned"] is False
    brains = superbrain.brains()
    nba = next(b for b in brains if b["sport"] == "basketball")
    assert nba["games"] == 2 and nba["teams_tracked"] == 2


# ---------------------------------------------------------------- Live re-pricing
def test_live_reprice_detects_goal_and_shifts():
    prev = [{"sport": "football", "home": "Arsenal", "away": "Chelsea",
             "score_home": "0", "score_away": "0", "state": "in"}]
    cur = [{"sport": "football", "home": "Arsenal", "away": "Chelsea",
            "score_home": "1", "score_away": "0", "state": "in", "clock": "23'"}]
    events = live_reprice.detect_events(prev, cur)
    assert len(events) == 1 and events[0]["type"] == "goal" and events[0]["scorer"] == "Arsenal"
    pred = {"outcomes": [{"key": "home", "probability": 0.5},
                         {"key": "draw", "probability": 0.25},
                         {"key": "away", "probability": 0.25}]}
    after = live_reprice.reprice(pred, 1, 0, "23'", "football")
    assert after["home"] > 0.5 and after["away"] < 0.25
    assert abs(after["home"] + after["draw"] + after["away"] - 1.0) < 0.01
    assert "not in this feed" in after["red_cards"]


# ---------------------------------------------------------------- History cache
def test_history_cache_merges_and_dedupes(monkeypatch):
    store = {}
    _patch_store(monkeypatch, history_cache, store)
    rows = [{"date": "2026-12-01", "competition": "E0", "home": "Arsenal", "away": "Chelsea", "hg": 2, "ag": 1}]
    assert history_cache.save(rows) == 1
    merged = history_cache.merge(rows + [{"date": "2026-12-02", "competition": "E0",
                                          "home": "Spurs", "away": "Fulham", "hg": 1, "ag": 1}])
    assert len(merged) == 2
    assert history_cache.status()["rows"] == 2


# ---------------------------------------------------------------- Boxing Brain
def test_boxing_brain_grades_and_caps(monkeypatch):
    store = {}
    _patch_store(monkeypatch, boxing_brain, store)
    out = boxing_brain.grade_fight("Fury", "Joshua", "Fury", "Fury", "KO", "KO")
    assert out["graded"] == 1 and out["correct"] == 1 and out["hit_pct"] == 100.0
    assert boxing_brain.confidence_cap("Fury") == 0.60  # under 5 graded fights: capped low
    assert boxing_brain.fighter_summary("Fury")["wins"] == 1


# ---------------------------------------------------------------- Parallel hub load
def test_hub_loads_sports_in_parallel(monkeypatch):
    from app.hub import Hub

    class Stub:
        def __init__(self, sid):
            self.id = sid

        def load(self):
            pass

    monkeypatch.setattr("app.hub.FACTORIES", [lambda: Stub("a"), lambda: Stub("b")])
    import app.hub as hub_mod

    monkeypatch.setattr(hub_mod, "RDK", type("R", (), {"build": staticmethod(lambda s: None)}), raising=False)
    hub = Hub()
    hub.load()
    assert hub.loaded is True and set(hub.snapshot()) == {"a", "b"}


# ---------------------------------------------------------------- Routes (HELIX)
def test_helix_routes_live(monkeypatch, tmp_path):
    monkeypatch.setattr("app.config.settings.cache_dir", tmp_path)
    app = create_app(load_data=False, access_key="")
    with TestClient(app) as client:
        assert client.get("/api/superteacher").status_code == 200
        assert client.get("/api/boxing/brain").status_code == 200
        r = client.post("/api/superteacher/grade", json={"model_results": {"momentum": {"n": 25, "correct": 7}}})
        assert r.status_code == 200 and r.json()["weights"]["momentum"] == 0.0
        r = client.post("/api/whatif", json={"lambda_home": 1.84, "lambda_away": 1.01, "rho": -0.111,
                                             "changes": [{"change": "striker_out", "team": "home"}]})
        assert r.status_code == 200
        assert r.json()["after"]["lambda_home"] < r.json()["base"]["lambda_home"]
        r = client.post("/api/gamedna/fx1/snapshot", json={"home": "Arsenal", "away": "Chelsea",
                                                           "kind": "lock", "probs": {"home": 0.6, "draw": 0.25, "away": 0.15},
                                                           "reason": "locked before kick-off",
                                                           "signals": {"lambda_home": 1.9, "lambda_away": 0.9}})
        assert r.status_code == 200
        dna = client.get("/api/gamedna/fx1").json()
        assert len(dna["timeline"]) == 1 and dna["dna"]["code"]
