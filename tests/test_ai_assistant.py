"""AI upgrades + AI ANALYSIS tests. Network-free.

Storage is monkeypatched to in-memory dicts so no files are written.
Every test asserts on numbers the test itself supplies — nothing here
relies on live data, and no colour or styling is involved (back end only).
"""

import pytest

from app import accuracy, ai_assistant


def _patch_store(monkeypatch, store):
    monkeypatch.setattr(ai_assistant, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(ai_assistant, "_write", lambda name, value: store.__setitem__(name, value))


def _pick(prob=0.72, ev=0.08):
    return {"selection": "Arsenal win", "prob": prob, "ev": ev,
            "biggest_risk": "a rotated defence after a midweek cup game"}


def _graded_picks():
    return [
        {"market": "o15", "league": "Premier League", "team": "Arsenal", "won": True, "confidence": 0.75},
        {"market": "o15", "league": "Premier League", "team": "Arsenal", "won": True, "confidence": 0.72},
        {"market": "o15", "league": "La Liga", "team": "Arsenal", "won": True, "confidence": 0.71},
        {"market": "btts", "league": "Premier League", "team": "Chelsea", "won": False, "confidence": 0.68},
        {"market": "btts", "league": "Premier League", "team": "Chelsea", "won": True, "confidence": 0.66},
        {"market": "btts", "league": "La Liga", "team": "Real Madrid", "won": False, "confidence": 0.65},
        {"market": "1X", "league": "Premier League", "team": "Liverpool", "won": True, "confidence": 0.78},
        {"market": "1X", "league": "Premier League", "team": "Liverpool", "won": True, "confidence": 0.74},
    ]


# ---------------------------------------------------------------- 1. Voice AI
def test_voice_answer_is_text_ready_for_tts_not_audio():
    out = ai_assistant.voice_answer("Arsenal win at 72%.")
    assert out["text"] == "Arsenal win at 72%."
    assert out["label"] == "text response ready for TTS"
    assert out["audio_generated"] is False
    assert out["speech"]["voice"] == "en-GB"
    assert out["speech"]["rate"] == 1.0
    assert "Arsenal win" in out["speech"]["ssml"]


def test_voice_answer_empty_text_gets_a_prompt():
    out = ai_assistant.voice_answer("   ")
    assert out["audio_generated"] is False
    assert "ask me" in out["text"].lower()


def test_voice_input_parses_teams_and_intent():
    out = ai_assistant.voice_input("Who wins Arsenal versus Chelsea?")
    assert out["intent"] == "prediction"
    assert out["team"] == "Arsenal v Chelsea"


def test_voice_input_best_picks_and_market():
    out = ai_assistant.voice_input("best BTTS picks in the Premier League today")
    assert out["intent"] == "best_picks"
    assert out["market"] == "btts"
    assert out["league"] == "Premier League"


def test_voice_input_never_invents_a_team():
    out = ai_assistant.voice_input("how accurate are you")
    assert out["intent"] == "accuracy"
    assert out["team"] is None


# ---------------------------------------------------------------- 2. AI debate
def test_debate_against_uses_real_fail_rate():
    out = ai_assistant.debate_pick(_pick(prob=0.72))
    assert out["fail_rate"] == 28
    assert "28" in out["against"]
    assert "72%" in out["for"]
    assert "rotated defence" in out["against"]


def test_debate_for_uses_ev_and_both_sides_differ():
    out = ai_assistant.debate_pick(_pick(prob=0.80, ev=0.12))
    assert out["fail_rate"] == 20
    assert "+12.0%" in out["for"]
    assert out["for"] != out["against"]


# ---------------------------------------------------------------- 3. AI researcher
def test_research_game_tags_every_claim_with_its_source():
    game = {"home": "Arsenal", "away": "Chelsea"}
    news = [
        {"topic": "injuries", "source": "PhysioRoom", "text": "Saka is fit and starts."},
        {"topic": "lineups", "source": "Club site", "text": "Chelsea rotate their back four."},
    ]
    out = ai_assistant.research_game(game, news)
    assert "PhysioRoom" in out["summary"]
    assert "Club site" in out["summary"]
    assert out["claims"][0]["topic"] == "injuries"
    assert len(out["claims"]) == 2


def test_research_game_with_no_news_says_so_and_invents_nothing():
    out = ai_assistant.research_game({"home": "Arsenal", "away": "Chelsea"}, [])
    assert out["summary"] == "no team news available"
    assert out["claims"] == []


def test_research_game_with_none_news_says_so():
    out = ai_assistant.research_game({"home": "Arsenal", "away": "Chelsea"}, None)
    assert out["summary"] == "no team news available"


# ---------------------------------------------------------------- 4. AI coach
def test_coach_learns_style_and_warns_on_coin_toss_market():
    out = ai_assistant.coach_advice(_graded_picks())
    assert out["n_graded"] == 8
    assert out["overall_hit_pct"] == 75.0
    assert out["style"] == "safe"  # avg confidence 0.71
    btts = next(m for m in out["by_market"] if m["market"] == "btts")
    assert btts["hit_pct"] == 33.3
    assert any("coin toss" in w for w in out["warnings"])
    assert any("btts" in w.lower() for w in out["warnings"])


def test_coach_with_no_graded_picks_says_so():
    out = ai_assistant.coach_advice([])
    assert out["n_graded"] == 0
    assert "No graded paper picks" in out["advice"][0]


def test_coach_ignores_ungraded_picks():
    picks = _graded_picks() + [{"market": "o15", "league": "Serie A", "won": None, "confidence": 0.9}]
    out = ai_assistant.coach_advice(picks)
    assert out["n_graded"] == 8


# ---------------------------------------------------------------- 5. Live commentary
def test_live_commentary_goal_uses_real_score_and_xg():
    event = {"type": "goal", "minute": 67, "player": "Saka", "home": "Arsenal",
             "away": "Chelsea", "home_score": 2, "away_score": 1,
             "xg_home": 1.84, "xg_away": 0.92}
    out = ai_assistant.live_commentary(event)
    assert "67'" in out["commentary"]
    assert "Saka" in out["commentary"]
    assert "Arsenal 2, Chelsea 1" in out["commentary"]
    assert "1.84" in out["commentary"]


def test_live_commentary_red_card_and_xg_jump():
    red = ai_assistant.live_commentary(
        {"type": "red_card", "minute": 55, "player": "Caicedo", "home": "Arsenal", "away": "Chelsea"})
    assert "RED CARD" in red["commentary"]
    assert "Caicedo" in red["commentary"]
    jump = ai_assistant.live_commentary(
        {"type": "xg_jump", "minute": 71, "team": "Arsenal", "xg": 2.10})
    assert "2.10" in jump["commentary"]


# ---------------------------------------------------------------- 6. Ask-it-anything
def test_ask_anything_general_question_is_labelled_not_a_prediction():
    out = ai_assistant.ask_anything("What does BTTS mean?")
    assert out["kind"] == "general"
    assert out["label"] == "general answer, not a prediction"
    assert "both teams to score" in out["answer"].lower()


def test_ask_anything_routes_prediction_questions_to_the_model():
    out = ai_assistant.ask_anything("Who will win Arsenal vs Chelsea?")
    assert out["kind"] == "prediction"
    assert out["routed_to"] == "model"
    assert "model" in out["answer"].lower()


def test_ask_anything_never_says_i_cant_and_is_honest_when_unknown():
    out = ai_assistant.ask_anything("What is the capital of Atlantis?")
    assert "can't" not in out["answer"].lower()
    assert "do not know" in out["answer"].lower()
    assert out["label"] == "general answer, not a prediction"


def test_ask_anything_explains_acca_rules():
    out = ai_assistant.ask_anything("How does the acca work?")
    assert "2 legs" in out["answer"]


# ---------------------------------------------------------------- 7. Thumbs learning
def test_record_feedback_stores_thumb_and_summary_shows_doubts(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    ai_assistant.record_feedback("fx1", "Arsenal win", "👍")
    ai_assistant.record_feedback("fx2", "BTTS Yes", "down")
    ai_assistant.record_feedback("fx3", "BTTS Yes", "👎")
    out = ai_assistant.user_feedback_summary()
    assert out["total"] == 3
    assert out["up"] == 1
    assert out["down"] == 2
    assert out["most_doubted"]["pick"] == "BTTS Yes"
    assert out["most_doubted"]["down"] == 2
    assert "never change model weights" in out["note"]


def test_record_feedback_rejects_bad_thumb(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    with pytest.raises(ValueError):
        ai_assistant.record_feedback("fx1", "Arsenal win", "maybe")


def test_feedback_summary_empty_is_honest(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    out = ai_assistant.user_feedback_summary()
    assert out["total"] == 0
    assert out["most_doubted"] is None


# ---------------------------------------------------------------- 8. Personas
def test_personas_share_identical_numbers():
    pick = _pick(prob=0.72, ev=0.08)
    results = {p: ai_assistant.persona_answer(p, pick)
               for p in ("veteran", "stats_nerd", "cautious_coach", "bold_punter")}
    numbers = [r["numbers"] for r in results.values()]
    assert all(n == numbers[0] for n in numbers)  # identical across all four personas
    only = numbers[0]
    assert only["prob"] == 0.72
    assert only["fail_rate_pct"] == 28
    assert only["ev"] == 0.08
    texts = {r["text"] for r in results.values()}
    assert len(texts) == 4  # but the voice differs


def test_persona_unknown_raises():
    with pytest.raises(ValueError):
        ai_assistant.persona_answer("pirate", _pick())


# ---------------------------------------------------------------- 9. Match previews
def test_match_preview_covers_all_sections_from_real_data():
    game = {"home": "Arsenal", "away": "Chelsea", "league": "Premier League",
            "home_form": "WWWDW", "away_form": "LDWDL",
            "h2h": "Arsenal won 3 of the last 5",
            "key_battle": "Saka vs Cucurella on the right",
            "player_to_watch": "Saka (4 goals in 5)",
            "biggest_risk": "Chelsea score late — 6 of their last 10 goals came after 75'",
            "pick": "Arsenal win", "confidence": 0.72, "predicted_score": "2-1"}
    out = ai_assistant.match_preview(game)
    for needle in ("WWWDW", "3 of the last 5", "Saka vs Cucurella",
                   "Saka (4 goals in 5)", "score late", "Arsenal win", "72%", "2-1"):
        assert needle in out["read"], needle
    assert out["sections"]["pick"] == "Arsenal win"


def test_match_preview_labels_missing_data():
    out = ai_assistant.match_preview({"home": "Arsenal", "away": "Chelsea"})
    assert "missing" in out["read"]


# ---------------------------------------------------------------- 10. Bias spotter
def test_spot_bias_favourite_team_overpicked():
    out = ai_assistant.spot_bias(_graded_picks())
    fav = next((p for p in out["patterns"] if p["pattern"] == "favourite_team_overpicked"), None)
    assert fav is not None
    assert fav["team"] == "Arsenal"
    assert fav["count"] == 3
    assert fav["share_pct"] == 37.5


def test_spot_bias_chasing_after_losses():
    picks = [
        {"market": "o15", "league": "Premier League", "won": False, "confidence": 0.60},
        {"market": "o15", "league": "Premier League", "won": True, "confidence": 0.85},
        {"market": "o15", "league": "Premier League", "won": False, "confidence": 0.60},
        {"market": "o15", "league": "Premier League", "won": True, "confidence": 0.85},
    ]
    out = ai_assistant.spot_bias(picks)
    chase = next((p for p in out["patterns"] if p["pattern"] == "chasing_after_losses"), None)
    assert chase is not None
    assert chase["count"] == 2


def test_spot_bias_empty_record_says_so():
    out = ai_assistant.spot_bias([])
    assert out["n_graded"] == 0
    assert out["patterns"] == []


# ---------------------------------------------------------------- 11. Simulator
def test_simulate_game_is_deterministic_and_labelled():
    game = {"fixture_id": "fx-sim-1", "home": "Arsenal", "away": "Chelsea",
            "lambda_home": 1.8, "lambda_away": 1.0, "prob_home": 0.55}
    first = ai_assistant.simulate_game(game)
    second = ai_assistant.simulate_game(game)
    assert first["story"] == second["story"]
    assert first["label"] == "a story from the probabilities, not a predicted real score"
    assert "Minute 0" in first["story"]
    assert "Minute 90" in first["story"]
    assert first["story_score"] == "0-1"
    assert "the story ends Arsenal 0, Chelsea 1" in first["story"]


def test_simulate_game_different_fixture_different_story():
    base = {"home": "Arsenal", "away": "Chelsea", "lambda_home": 1.8,
            "lambda_away": 1.0, "prob_home": 0.55}
    a = ai_assistant.simulate_game({**base, "fixture_id": "fx-a"})
    b = ai_assistant.simulate_game({**base, "fixture_id": "fx-b"})
    assert a["story"] != b["story"]


# ---------------------------------------------------------------- 12. AI memory
def test_memory_remembers_and_recalls_user_facts(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    ai_assistant.remember_user_fact("team_followed", "Arsenal")
    ai_assistant.remember_user_fact("acca_watched", "Safe Acca 9 Dec")
    ai_assistant.remember_user_fact("team_followed", "Arsenal")  # duplicate: stored once
    out = ai_assistant.recall_user_context()
    assert out["grouped"]["team_followed"] == ["Arsenal"]
    assert "Arsenal" in out["summary"]
    assert "Safe Acca 9 Dec" in out["summary"]
    assert len(out["facts"]) == 2


def test_memory_rejects_unknown_kind(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    with pytest.raises(ValueError):
        ai_assistant.remember_user_fact("password", "hunter2")


def test_memory_empty_is_honest(monkeypatch):
    store = {}
    _patch_store(monkeypatch, store)
    out = ai_assistant.recall_user_context()
    assert out["facts"] == []
    assert "Nothing remembered yet" in out["summary"]


# ---------------------------------------------------------------- 13. Per-game chat
def test_game_chat_answers_from_the_games_numbers_only():
    game = {"home": "Arsenal", "away": "Chelsea", "predicted_score": "2-1",
            "pick": "Arsenal win", "confidence": 0.72, "btts_pct": 0.58,
            "over25_pct": 0.52, "lambda_home": 1.8, "lambda_away": 1.0,
            "home_form": "WWWDW", "away_form": "LDWDL",
            "h2h": "Arsenal won 3 of the last 5"}
    assert "2-1" in ai_assistant.game_chat("fx1", "What is the predicted score?", game)["answer"]
    assert "58%" in ai_assistant.game_chat("fx1", "Will both teams score?", game)["answer"]
    assert "1.80" in ai_assistant.game_chat("fx1", "How many goals?", game)["answer"]
    assert "WWWDW" in ai_assistant.game_chat("fx1", "What is the form?", game)["answer"]
    assert "3 of the last 5" in ai_assistant.game_chat("fx1", "Head to head?", game)["answer"]


def test_game_chat_admits_missing_numbers():
    game = {"home": "Arsenal", "away": "Chelsea", "predicted_score": "2-1"}
    out = ai_assistant.game_chat("fx1", "Will both teams score?", game)
    assert "not known" in out["answer"]
    out = ai_assistant.game_chat("fx1", "What is the predicted score?", {})
    assert "no data" in out["answer"].lower()


# ---------------------------------------------------------------- 14. Upset finder
def test_upset_finder_ranks_biggest_disagreement_first():
    fixtures = [
        {"fixture_id": "a", "home": "Arsenal", "away": "Chelsea",
         "selection": "Arsenal win", "model_prob": 0.70, "book_odds": 2.0},
        {"fixture_id": "b", "home": "Luton", "away": "Man City",
         "selection": "Luton win", "model_prob": 0.30, "book_odds": 10.0},
        {"fixture_id": "c", "home": "Spurs", "away": "Villa",
         "selection": "Spurs win", "model_prob": 0.55, "book_prob": 0.54},
        {"fixture_id": "d", "home": "Everton", "away": "Fulham",
         "selection": "Everton win"},  # no numbers at all
    ]
    out = ai_assistant.upset_finder(fixtures)
    assert [u["fixture_id"] for u in out["upsets"]] == ["a", "b", "c"]
    assert out["upsets"][0]["gap"] == pytest.approx(0.20)
    assert "model higher" in out["upsets"][0]["reason"]
    assert len(out["unranked"]) == 1
    assert "cannot measure" in out["unranked"][0]["reason"]


# ---------------------------------------------------------------- 15. Player analysis
def test_player_analysis_covers_form_xg_fitness_and_if_out():
    stats = {"form": "4 goals in last 5", "goals_last_5": 4,
             "record_vs_team": "3 goals in 4 games vs Chelsea",
             "opponent": "Chelsea", "xg": 0.62, "fitness": "fit",
             "team_goals_share": 0.35}
    out = ai_assistant.player_analysis("Saka", stats)
    for needle in ("4 goals in last 5", "3 goals in 4 games", "0.62", "fit", "35%"):
        assert needle in out["analysis"], needle


def test_player_analysis_labels_missing_stats():
    out = ai_assistant.player_analysis("Unknown Player", {})
    assert out["analysis"].count("missing") >= 3
    assert out["fields"]["xg"] == "missing"
    assert "not guessed" in out["analysis"]


# ---------------------------------------------------------------- 16. League analysis
def test_league_analysis_story_hot_cold_and_best_picks():
    games = [
        {"home": "Arsenal", "away": "Chelsea", "predicted_score": "2-1",
         "actual_score": "3-1", "xg_total": 2.4, "home_form": "WWWDW",
         "away_form": "LDWDL", "pick": "Arsenal win", "confidence": 0.72},
        {"home": "Liverpool", "away": "Spurs", "predicted_score": "2-0",
         "actual_score": "2-2", "xg_total": 2.8, "home_form": "WWWWW",
         "away_form": "LLLWD", "pick": "Liverpool win", "confidence": 0.68},
        {"home": "Villa", "away": "Everton", "predicted_score": "1-1",
         "actual_score": "1-0", "xg_total": 2.2, "home_form": "WDLWW",
         "away_form": "LLLLW", "pick": "Draw", "confidence": 0.40},
    ]
    out = ai_assistant.league_analysis("Premier League", games)
    assert "Premier League" in out["story"]
    assert out["goals"]["avg_actual_total"] == pytest.approx(3.0, abs=0.01)
    assert out["xg"]["avg_overperformance"] == pytest.approx(0.53, abs=0.01)
    assert any(h["team"] == "Liverpool" for h in out["hot"])
    assert any(c["team"] == "Everton" for c in out["cold"])
    assert len(out["best_picks"]) == 3
    assert out["best_picks"][0]["confidence"] == 0.72


def test_league_analysis_empty_games():
    out = ai_assistant.league_analysis("La Liga", [])
    assert "No games supplied" in out["story"]
    assert out["best_picks"] == []


# ---------------------------------------------------------------- 17. AI lessons
def test_ai_lessons_come_from_the_locked_record(monkeypatch):
    store = {"lessons.json": [
        {"fixture_id": "f1", "predicted": "2-1", "actual": "0-2",
         "reason": "wrongWinner", "at": "2026-12-09T10:00:00Z",
         "learned": "Re-fit this league's goal rate."},
        {"fixture_id": "f2", "predicted": "1-0", "actual": "1-3",
         "reason": "wrongWinner", "at": "2026-12-09T11:00:00Z",
         "learned": "Re-fit this league's goal rate."},
        {"fixture_id": "f3", "predicted": "1-0", "actual": "2-2",
         "reason": "injuryLineupMiss", "at": "2026-12-09T12:00:00Z",
         "learned": "Re-fit this league's goal rate."},
    ]}
    monkeypatch.setattr(accuracy, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(accuracy, "_write", lambda name, value: store.__setitem__(name, value))
    out = ai_assistant.ai_lessons()
    assert out["total_lessons"] == 3
    top = out["lessons"][0]
    assert top["reason"] == "wrongWinner"
    assert top["count"] == 2
    assert "wrong winner" in top["line"]
    assert "re-fit" in top["what_changed"]
    assert any(l["reason"] == "injuryLineupMiss" for l in out["lessons"])


def test_ai_lessons_empty_record(monkeypatch):
    store = {}
    monkeypatch.setattr(accuracy, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(accuracy, "_write", lambda name, value: store.__setitem__(name, value))
    out = ai_assistant.ai_lessons()
    assert out["total_lessons"] == 0
    assert out["lessons"] == []


# ---------------------------------------------------------------- 18. Acca explainer
def test_acca_explainer_sentence_per_leg_and_swap_for_weak_leg():
    legs = [
        {"fixture_id": "fx1", "selection": "Arsenal Over 1.5", "market": "o15",
         "probability": 0.78, "hit_rate": 0.79, "home": "Arsenal", "away": "Chelsea"},
        {"fixture_id": "fx2", "selection": "BTTS Yes", "market": "btts",
         "probability": 0.54, "hit_rate": 0.54, "home": "Spurs", "away": "Villa"},
    ]
    candidates = [
        {"fixture_id": "fx3", "key": "o15", "probability": 0.76,
         "selection": "Liverpool Over 1.5", "home": "Liverpool", "away": "Spurs"},
    ]
    out = ai_assistant.acca_explainer(legs, candidates)
    assert out["n_legs"] == 2
    assert "79%" in out["legs"][0]["sentence"]
    assert out["legs"][0]["weak"] is False
    assert out["legs"][1]["weak"] is True
    assert "WEAK" in out["legs"][1]["sentence"]
    assert len(out["swaps"]) == 1
    assert "Liverpool Over 1.5" in out["swaps"][0]["suggestion"]
    assert out["combined_prob"] == pytest.approx(0.78 * 0.54)


def test_acca_explainer_no_swap_passes_the_checks():
    legs = [{"fixture_id": "fx2", "selection": "BTTS Yes", "market": "btts",
             "probability": 0.54, "home": "Spurs", "away": "Villa"}]
    out = ai_assistant.acca_explainer(legs, [])
    assert out["swaps"][0]["suggestion"] == "no swap passes the checks"
    out = ai_assistant.acca_explainer(legs)
    assert out["swaps"][0]["suggestion"] == "no swap passes the checks"


def test_acca_explainer_empty_legs():
    out = ai_assistant.acca_explainer([])
    assert out["legs"] == []
    assert out["swaps"] == []
    assert out["combined_prob"] is None


# ---------------------------------------------------------------- route specs
def test_routes_cover_all_functions():
    names = {r["function"].split(".")[-1] for r in ai_assistant.ROUTES}
    expected = {"voice_answer", "voice_input", "debate_pick", "research_game",
                "coach_advice", "live_commentary", "ask_anything", "record_feedback",
                "user_feedback_summary", "persona_answer", "match_preview", "spot_bias",
                "simulate_game", "remember_user_fact", "recall_user_context", "game_chat",
                "upset_finder", "player_analysis", "league_analysis", "ai_lessons",
                "acca_explainer"}
    assert names == expected
    assert len(ai_assistant.ROUTES) == 21
    for route in ai_assistant.ROUTES:
        assert route["method"] in {"GET", "POST"}
        assert route["path"].startswith("/api/ai/")
        assert "response" in route
