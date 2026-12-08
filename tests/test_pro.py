"""God Mode, tools, chat and RDK AI helpers."""

from datetime import date

from fastapi.testclient import TestClient

from app import chat, godmode
from app.main import create_app
from app.rdk_ai.features import FOOTBALL_FEATURES, GENERIC_FEATURES, TeamState, devig
from app.sports.common import ScoredGame
from app.sports.points_sports import PointsSport


def test_kelly_is_zero_without_edge_and_capped():
    assert godmode.kelly(0.5, 1.9) == 0.0
    assert godmode.kelly(0.5, None) == 0.0
    assert 0 < godmode.kelly(0.6, 2.0) <= 0.05
    assert godmode.kelly(0.95, 5.0) == 0.05


def test_american_odds_convert():
    assert godmode.american_to_decimal(150) == 2.5
    assert round(godmode.american_to_decimal(-200), 3) == 1.5
    assert godmode.american_to_decimal("1.8") == 1.8
    assert godmode.american_to_decimal(None) is None


def test_settle_markets():
    pick = lambda key: {"key": key}  # noqa: E731
    assert godmode._settle_one(pick("home"), 2, 1)
    assert godmode._settle_one(pick("1X"), 1, 1)
    assert not godmode._settle_one(pick("X2"), 2, 0)
    assert godmode._settle_one(pick("o15"), 1, 1)
    assert not godmode._settle_one(pick("o25"), 1, 1)
    assert godmode._settle_one(pick("btts_y"), 1, 2)
    assert godmode._settle_one(pick("u25"), 0, 0)


def test_simulate_from_goal_grid_sums_to_one():
    grid = [[0.1, 0.05, 0.02], [0.15, 0.1, 0.03], [0.2, 0.15, 0.2]]
    pred = {"score_matrix": {"home_labels": ["0", "1", "2"], "probabilities": grid}, "outcomes": []}
    sim = godmode.simulate(pred, 10000)
    assert sim["sims"] == 10000
    assert abs(sim["home_win"] + sim["draw"] + sim["away_win"] - 1) < 1e-6
    assert sim["scores"] and sim["goals"]
    assert sim["home_win"] > sim["away_win"]


def test_simulate_without_plain_grid_uses_outcomes():
    pred = {"score_matrix": {"home_labels": ["<90", "90-99"], "probabilities": [[0.5, 0.5], [0, 0]]},
            "outcomes": [{"key": "home", "probability": 0.7}, {"key": "away", "probability": 0.3}]}
    sim = godmode.simulate(pred, 10000)
    assert abs(sim["home_win"] - 0.7) < 0.03
    assert sim["scores"] == []


def test_devig_and_feature_lengths():
    probs = devig([2.0, 3.5, 4.0])
    assert abs(sum(probs) - 1) < 1e-9
    assert devig([None, 2, 3]) is None
    state = TeamState("football")
    for i in range(6):
        state.update("A", "B", date(2024, 1, 1 + i * 3), 2, 0)
    feats = state.features("A", "B", date(2024, 2, 1), odds=(1.5, 4.0, 6.0))
    assert len(feats) == len(FOOTBALL_FEATURES)
    assert state.elo["A"] > state.elo["B"]
    generic = TeamState("basketball")
    generic.update("X", "Y", date(2024, 1, 1), 110, 100)
    assert len(generic.features("X", "Y", date(2024, 1, 3))) == len(GENERIC_FEATURES)


def test_points_games_are_deduplicated():
    g = lambda hs: ScoredGame(date=date(2025, 1, 1), home="A", away="B", hs=hs, as_=None if hs is None else 90, home_key="a", away_key="b")  # noqa: E731
    out = PointsSport._dedupe([g(None), g(100), g(100)])
    assert len(out) == 1 and out[0].hs == 100


def test_chat_overclaim_filter():
    assert chat._overclaims("This is a guaranteed win.")
    assert chat._overclaims("A sure thing tonight")
    assert not chat._overclaims("These are estimates, not a guaranteed win.")
    assert not chat._overclaims("Porto or draw is 94%. Even strong picks can lose.")


def test_pro_routes_answer_with_no_data():
    with TestClient(create_app(load_data=False, access_key="")) as client:
        gm = client.get("/api/godmode?threshold=0.7")
        assert gm.status_code in (200, 503)
        if gm.status_code == 200:
            assert gm.json()["threshold"] == 0.7
        reply = client.post("/api/chat", json={"message": "best picks", "llm": False}).json()
        assert reply["source"] == "rules"
        assert client.get("/api/push/key").json()["enabled"] in (True, False)
        assert "alerts" in client.get("/api/alerts").json()
        page = client.get("/").text
        assert "GOD MODE" in page and "pro.js" in page and "begambleaware" in page


def test_godmode_requires_key_when_private():
    import hashlib

    digest = hashlib.sha256(b"test-key-not-real").hexdigest()
    with TestClient(create_app(load_data=False, access_key_sha256=digest), base_url="https://testserver") as client:
        assert client.get("/api/godmode").status_code == 401
        assert client.post("/api/chat", json={"message": "hi"}).status_code == 401
