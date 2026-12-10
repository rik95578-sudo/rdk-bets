"""RDK AI CHAT — full communication, like Muse talks to Ricardo.

Style rules pinned here (CHAT_STYLE in app/chat.py): plain English with a
reason, not just numbers; a second turn remembers the first; a correction
is remembered; a "no" stops the offer; general chat is general chat, never
mixed up with a prediction. Network-free; storage is monkeypatched to
in-memory dicts so no files are written.
"""

import pytest

from app import ai_assistant, chat
from tests.test_chat_fix import PRED, _FakeHub, _history


def _patch_store(monkeypatch, store):
    monkeypatch.setattr(ai_assistant, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(ai_assistant, "_write", lambda name, value: store.__setitem__(name, value))


# ---------------------------------------------------------------- plain English, with a reason
def test_reply_is_plain_english_with_a_reason_not_just_numbers():
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    text = out["answer"]
    assert "56%" in text  # the number is there
    assert "Why:" in text  # and so is the reason, in words
    assert len(text.split()) > 15  # sentences, not a bare scoreline
    assert "Arsenal" in text and "Chelsea" in text


def test_first_turn_greets_ricardo_by_name():
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    assert out["answer"].startswith("Hi Ricardo")


def test_reply_brings_up_what_it_remembers(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    ai_assistant.remember_user_fact("team_followed", "Arsenal")
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    assert "You follow Arsenal." in out["answer"]


# ---------------------------------------------------------------- memory across turns
def test_second_turn_remembers_the_first():
    out = chat.answer(_FakeHub(), "why?", history=_history(), use_llm=False)
    assert "Arsenal" in out["answer"] and "Chelsea" in out["answer"]


def test_followup_offers_the_next_step():
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    assert out["followups"]
    assert any("acca" in f.lower() for f in out["followups"])


def test_what_else_gives_more_not_the_same_list(monkeypatch):
    calls = {"n": 0}

    def _fake_god_mode(hub, threshold=0.70, days=7):
        calls["n"] += 1
        return {"picks": [{"selection": f"Pick {i}", "home": "Home", "away": "Away",
                           "probability": 0.71, "market": "Match winner", "sport": "football",
                           "start_time": "2026-12-10T20:00:00Z"} for i in range(8)]}

    monkeypatch.setattr(chat, "god_mode", _fake_god_mode)
    chat._PICKS_CACHE.update({"at": 0.0, "threshold": None, "picks": []})
    first = chat.answer(_FakeHub(), "best picks", history=[], use_llm=False)
    assert "Pick 0" in first["answer"]
    more = chat.answer(_FakeHub(), "what else?", history=_history(), use_llm=False)
    assert "Pick 5" in more["answer"]
    assert "Pick 0" not in more["answer"]


# ---------------------------------------------------------------- listening: correction + "no"
def test_correction_is_remembered_and_acknowledged(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    out = chat.answer(_FakeHub(), "No, I meant Arsenal v Chelsea", history=_history(), use_llm=False)
    assert "thanks for correcting me" in out["answer"]
    assert "Arsenal" in out["answer"]
    recalled = ai_assistant.recall_user_context()
    assert any("Correction from Ricardo" in f.get("value", "") for f in recalled["facts"])


def test_no_stops_the_offer_without_pushing():
    offer_history = [
        {"role": "assistant", "content": "Want me to build tonight's acca from the strongest of these?"},
    ]
    out = chat.answer(_FakeHub(), "no", history=offer_history, use_llm=False)
    assert "No problem" in out["answer"]
    assert out["followups"] == []
    assert out["data"].get("stopped") is True


def test_no_on_its_own_does_not_pretend_an_offer_was_made():
    out = chat.answer(_FakeHub(), "no", history=[], use_llm=False)
    assert "couldn't match" in out["answer"]


# ---------------------------------------------------------------- honesty + general chat
def test_general_question_is_general_chat_not_a_prediction():
    out = chat.answer(_FakeHub(), "What does BTTS mean?", history=[], use_llm=False)
    assert out["data"].get("kind") == "general"
    assert "both teams to score" in out["answer"].lower()
    assert "2-1" not in out["answer"]


def test_unknown_general_question_is_honest_not_invented():
    out = chat.answer(_FakeHub(), "What is the capital of France?", history=[], use_llm=False)
    assert "do not know" in out["answer"].lower() or "couldn't match" in out["answer"].lower()
    assert "Paris" not in out["answer"]


def test_never_promises_a_win():
    out = chat.answer(_FakeHub(), "Arsenal v Chelsea", history=[], use_llm=False)
    assert "guaranteed" not in out["answer"].lower()
    assert "sure thing" not in out["answer"].lower()


def test_chat_style_section_exists_in_code():
    assert "Ricardo" in chat.CHAT_STYLE["name"]
    assert "no" in chat.CHAT_STYLE["listening"]
    assert "never invents" in chat.CHAT_STYLE["honesty"]
    assert "general" in chat.CHAT_STYLE["general_chat"]


def test_voice_payload_is_on_every_style_reply():
    out = chat.answer(_FakeHub(), "What does BTTS mean?", history=[], use_llm=False)
    assert out["voice"]["audio_generated"] is False
    assert len(out["voice"]["text"]) <= 600
