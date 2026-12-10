"""RDK AI CHAT fix — regression tests. Network-free.

Diagnosis (9-10 Dec 2026 audit): Send worked but a reply took ~19s, because
every message waited on the remote LLM (14s timeout) and re-computed the
whole God Mode list; the chat had no context about the game on screen, no
memory across turns, and Speak failed silently where the browser has no
speech recognition. Every test here pins one of those fixes.
"""

import time

import pytest
from fastapi.testclient import TestClient

from app import chat
from app.main import create_app

PRED = {
    "home": "Arsenal", "away": "Chelsea", "competition_name": "Premier League",
    "sport_name": "Football",
    "outcomes": [{"label": "Arsenal win", "probability": 0.56},
                 {"label": "Draw", "probability": 0.27},
                 {"label": "Chelsea win", "probability": 0.17}],
    "most_likely_scores": [{"label": "2-1", "probability": 0.12},
                           {"label": "1-1", "probability": 0.11}],
    "markets": [
        {"key": "ou25", "label": "Over/Under 2.5",
         "selections": [{"label": "Over 2.5", "probability": 0.54},
                        {"label": "Under 2.5", "probability": 0.46}]},
        {"key": "btts", "label": "Both teams to score",
         "selections": [{"label": "Yes", "probability": 0.55},
                        {"label": "No", "probability": 0.45}]},
    ],
    "analysis": {"key_factors": ["Arsenal's home xG is 1.87.",
                                 "Chelsea have lost 3 of their last 5 away."]},
}


class _FakeSport:
    def predict(self, home=None, away=None, **_kw):
        if home and away and "arsenal" in str(home).lower() and "chelsea" in str(away).lower():
            return dict(PRED)
        raise ValueError("no such fixture")

    def fixtures_public(self, _comp=None, _n=30):
        return [{"home": "Arsenal", "away": "Chelsea", "id": "fx-ars-che"}]


class _FakeHub:
    def get(self, sid):
        return _FakeSport() if sid == "football" else None

    def snapshot(self):
        return {"football": _FakeSport()}


def _history(match="Arsenal v Chelsea"):
    return [{"role": "user", "content": match},
            {"role": "assistant", "content": "Arsenal v Chelsea: Arsenal win 56%."}]


# ---------------------------------------------------------------- speed
def test_llm_timeout_is_short_so_a_slow_llm_cannot_hold_the_chat():
    assert chat.LLM_TIMEOUT <= 5.0


def test_best_picks_answer_is_fast_and_needs_no_llm(monkeypatch):
    calls = {"n": 0}

    def _fake_god_mode(hub, threshold=0.70, days=7):
        calls["n"] += 1
        return {"picks": [{"selection": "Arsenal win", "home": "Arsenal", "away": "Chelsea",
                           "probability": 0.72, "market": "Match winner", "sport": "football",
                           "start_time": "2026-12-10T20:00:00Z"}]}

    monkeypatch.setattr(chat, "god_mode", _fake_god_mode)
    monkeypatch.setattr(chat, "_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM must not be called for a picks list")))
    chat._PICKS_CACHE.update({"at": 0.0, "threshold": None, "picks": []})
    start = time.monotonic()
    out = chat.answer(_FakeHub(), "best picks this week", history=[], use_llm=True)
    elapsed = time.monotonic() - start
    assert out["source"] == "rules"
    assert "Arsenal win" in out["answer"]
    assert elapsed < 5.0


def test_god_mode_picks_are_cached_for_a_minute(monkeypatch):
    calls = {"n": 0}

    def _fake_god_mode(hub, threshold=0.70, days=7):
        calls["n"] += 1
        return {"picks": []}

    monkeypatch.setattr(chat, "god_mode", _fake_god_mode)
    chat._PICKS_CACHE.update({"at": 0.0, "threshold": None, "picks": []})
    chat.rule_answer(_FakeHub(), "best picks", history=[])
    chat.rule_answer(_FakeHub(), "best picks", history=[])
    assert calls["n"] == 1


def test_chat_route_answers_best_picks_fast():
    with TestClient(create_app(load_data=False, access_key="")) as client:
        start = time.monotonic()
        r = client.post("/api/chat", json={"message": "best picks", "llm": False})
        assert time.monotonic() - start < 5.0
        assert r.status_code == 200
        body = r.json()
        assert body["source"] == "rules"
        assert body["followups"], "every reply offers a next step"


# ---------------------------------------------------------------- context
def test_second_turn_remembers_the_first():
    out = chat.answer(_FakeHub(), "why?", history=_history(), use_llm=False)
    assert "Arsenal" in out["answer"] and "Chelsea" in out["answer"]
    assert "Why:" in out["answer"] or "reasoning" in out["answer"]
    assert out["data"].get("prediction") is not None


def test_followup_btts_uses_the_same_game():
    out = chat.answer(_FakeHub(), "what about BTTS?", history=_history(), use_llm=False)
    assert "Both teams to score" in out["answer"]
    assert "55%" in out["answer"]


def test_per_game_question_uses_that_fixtures_numbers():
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    assert "2-1" in out["answer"]
    assert "56%" in out["answer"]
    assert "Why:" in out["answer"]
    assert out["data"]["prediction"]["home"] == "Arsenal"


def test_single_team_question_finds_the_only_fixture():
    out = chat.answer(_FakeHub(), "Will Arsenal win tonight?", history=[], use_llm=False)
    assert "Arsenal" in out["answer"] and "56%" in out["answer"]


def test_unknown_fixture_is_honest_not_invented():
    out = chat.answer(_FakeHub(), "Zanzibar v Quixote", history=[], use_llm=False)
    assert "couldn't match" in out["answer"]
    assert "2-1" not in out["answer"]
    assert out["data"].get("prediction") is None


def test_game_chat_route_with_unknown_fixture_admits_no_data():
    with TestClient(create_app(load_data=False, access_key="")) as client:
        r = client.post("/api/ai/game-chat", json={"fixture_id": "no-such-fixture",
                                                    "question": "What is the predicted score?"})
        assert r.status_code == 200
        assert "no data" in r.json()["answer"]
        assert "2-1" not in r.json()["answer"]


def test_context_prediction_resolves_followups_without_history():
    ctx = {"prediction": PRED}
    out = chat.answer(_FakeHub(), "why?", history=[], context=ctx, use_llm=False)
    assert "arsenal" in out["answer"].lower()
    assert "Chelsea" in out["answer"]


# ---------------------------------------------------------------- voice / shape
def test_every_reply_ships_a_voice_payload():
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    voice = out["voice"]
    assert voice["audio_generated"] is False
    assert "Arsenal" in voice["text"]
    assert len(voice["text"]) <= 600
    assert "•" not in voice["text"]


def test_every_reply_offers_followups():
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    assert out["followups"]
    assert any("BTTS" in f for f in out["followups"])


def test_chat_js_has_timeout_followups_and_mic_message():
    import pathlib

    pro = pathlib.Path(__file__).resolve().parent.parent.joinpath("app/static/js/pro.js").read_text()
    assert "AbortController" in pro
    assert "25000" in pro
    assert "data-followup" in pro
    assert "chatFollowups" in pro
    assert "Voice input isn't available in this browser" in pro
    assert "currentPrediction" in pro
    app_js = pathlib.Path(__file__).resolve().parent.parent.joinpath("app/static/js/app.js").read_text()
    assert "currentPrediction" in app_js
