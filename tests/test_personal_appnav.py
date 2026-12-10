"""Tests for app.personal (NEWS / DAILY / PERSONAL) and app.appnav
(NAVIGATION / APP). Pure functions + storage-backed state faked in-memory
via monkeypatched _read/_write, so no disk or network is touched."""

import hashlib
from pathlib import Path

import pytest

from app import appnav, personal
from app.personal import PaperBankroll


# ---------------------------------------------------------------- helpers
@pytest.fixture
def fake_store(monkeypatch):
    """Dict-backed storage for both modules."""
    store = {}

    def read(name, default):
        return store.get(name, default)

    def write(name, value):
        store[name] = value

    monkeypatch.setattr(personal, "_read", read)
    monkeypatch.setattr(personal, "_write", write)
    monkeypatch.setattr(appnav, "_read", read)
    monkeypatch.setattr(appnav, "_write", write)
    return store


def _fx(**kw):
    base = {"id": "f1", "sport": "football", "league": "Premier League",
            "home": "Arsenal", "away": "Chelsea",
            "start_time": "2026-12-09T20:00:00+00:00",
            "pick": "Arsenal", "confidence": 72, "predicted_score": "2-1",
            "btts_pct": 58, "over25_pct": 55, "under25_pct": 45,
            "probs": {"home": 55, "draw": 25, "away": 20}}
    base.update(kw)
    return base


def _cand(**kw):
    base = {"fixture_id": "f1", "key": "o15", "probability": 0.78,
            "selection": "Over 1.5 goals", "home": "Arsenal", "away": "Chelsea"}
    base.update(kw)
    return base


# ---------------------------------------------------------------- 1. news
def test_scan_news_empty_says_no_news():
    out = personal.scan_news([])
    assert out["status"] == "no team news available"
    assert out["count"] == 0
    assert personal.scan_news(None)["status"] == "no team news available"


def test_scan_news_names_source_and_moves():
    out = personal.scan_news([{
        "title": "Saka out with a hamstring injury", "source": "BBC Sport",
        "teams": ["Arsenal"], "kind": "injury"}])
    assert out["count"] == 1
    item = out["items"][0]
    assert "BBC Sport" in item["summary"]
    assert "expected goals (xG)" in item["moves"]
    assert "Arsenal" in out["by_team"]
    assert "BBC Sport" in out["by_team"]["Arsenal"][0]


def test_news_impact_unknown_kind_moves_nothing():
    impact = personal.news_impact({"title": "x", "source": "s", "kind": "rumour"})
    assert impact["moves"] == []
    assert "not recognised" in impact["note"]


@pytest.mark.parametrize("kind,moved", [
    ("lineup", "predicted lineups"), ("manager", "form weighting"),
    ("transfer", "predicted lineups"), ("form", "form weighting"),
])
def test_news_impact_kinds(kind, moved):
    assert moved in personal.news_impact({"kind": kind, "title": "t", "source": "s"})["moves"]


# ---------------------------------------------------------------- 2. daily brief
def test_daily_brief_best_five_traps_and_time():
    fixtures = [_fx(id=f"f{i}", confidence=c)
                for i, c in enumerate([90, 85, 80, 75, 70, 55, 50])]
    fixtures.append(_fx(id="low", home="Wolves", away="Burnley", confidence=40))
    brief = personal.daily_brief(fixtures, acca={"status": "safe acca", "legs": [1, 2]},
                                 lessons=[{"fixture_id": "f0", "predicted": "2-1",
                                           "actual": "0-0", "reason": "wrongWinner"}])
    assert brief["generated_at"] and brief["date"]
    assert len(brief["best_picks"]) == 5
    assert brief["best_picks"][0]["confidence"] == 90
    assert len(brief["traps_to_avoid"]) == 3
    assert brief["acca"]["status"] == "safe acca"
    assert len(brief["overnight_changes"]) == 1


def test_daily_brief_no_data_is_honest():
    brief = personal.daily_brief([])
    assert brief["best_picks"] == []
    assert brief["traps_to_avoid"] == []
    assert brief["overnight_note"] == "No overnight changes recorded."


# ---------------------------------------------------------------- 3. paper bankroll
def test_bankroll_starts_1000_and_quarter_kelly_stake():
    bank = PaperBankroll()
    assert bank.balance == 1000.0
    assert bank.stake(0.60, 2.0) > 0
    assert bank.stake(0.40, 2.0) == 0.0  # no edge, no stake
    assert bank.stake(0.60, None) == 0.0  # no price, no stake


def test_bankroll_record_and_settle_win():
    bank = PaperBankroll()
    bet = bank.record_bet("f1", "Over 1.5", 0.78, 1.50)
    assert bet["accepted"] is True
    assert bank.balance == 1000.0 - bet["stake"]
    settled = bank.settle_bet("f1", won=True)
    assert settled["status"] == "won"
    assert settled["profit"] == round(bet["stake"] * 0.5, 2)
    assert bank.profit == settled["profit"]
    assert bank.roi_pct == round(100 * bank.profit / 1000, 1)


def test_bankroll_stop_loss_pauses_after_minus_20_percent_in_a_day(fake_store):
    bank = PaperBankroll()
    for i in range(4):
        bet = bank.record_bet(f"f{i}", "pick", 0.80, 1.50, stake=50.0)
        assert bet["accepted"] is True
        bank.settle_bet(f"f{i}", won=False)
    assert bank.status()["today_net"] == -200.0
    assert bank.paused is True
    refused = bank.record_bet("f9", "pick", 0.80, 1.50, stake=10.0)
    assert refused["accepted"] is False
    assert "stop-loss" in refused["reason"]
    assert "Paper money only" in bank.status()["note"]


def test_bankroll_settle_unknown_fixture():
    assert PaperBankroll().settle_bet("nope", won=True)["accepted"] is False


def test_bankroll_roundtrip_via_dict():
    bank = PaperBankroll()
    bank.record_bet("f1", "pick", 0.78, 1.50, stake=20.0)
    restored = PaperBankroll.from_dict(bank.to_dict())
    assert restored.balance == bank.balance
    assert len(restored.bets) == 1


# ---------------------------------------------------------------- 4. follows + smart alerts
def test_follow_team_dedupes_and_lists(fake_store):
    assert personal.follow_team("Arsenal") == ["Arsenal"]
    assert personal.follow_team("arsenal") == ["Arsenal"]
    assert personal.followed_teams() == ["Arsenal"]
    assert personal.unfollow_team("Arsenal") == []


def test_smart_alerts_only_three_kinds_for_followed():
    events = [
        {"kind": "star_out", "team": "Arsenal", "detail": "Saka out"},
        {"kind": "lineup_change", "team": "Chelsea", "detail": "XI change"},
        {"kind": "transfer", "team": "Arsenal", "detail": "New signing"},
        {"kind": "sharp_money_move", "league": "Premier League", "detail": "Money in"},
        {"kind": "star_out", "team": "Liverpool", "detail": "Salah out"},
    ]
    alerts = personal.smart_alerts(["Arsenal", "Premier League"], events)
    kinds = [a["kind"] for a in alerts]
    assert kinds == ["star_out", "sharp_money_move"]
    assert all("Saka" in a["body"] or "Money" in a["body"] for a in alerts)


def test_smart_alerts_silent_when_nothing_followed():
    assert personal.smart_alerts([], [{"kind": "star_out", "team": "Arsenal"}]) == []


# ---------------------------------------------------------------- 5. why page
def test_why_page_full_and_honest_gaps():
    page = personal.why_page(_fx(form={"home": "WWDLW", "away": "LDWWW"},
                                 lambda_home=1.8, lambda_away=1.1,
                                 biggest_risk="Saka may be rested",
                                 verdict="BET"))
    assert page["pick"] == "Arsenal"
    assert "1.80" in page["xg"] and "WWDLW" in page["form"]
    assert "Saka may be rested" in page["risk"]
    assert "AGAINST" in page["second_opinion"]
    assert page["verdict"] == "BET"


def test_why_page_missing_inputs_labelled():
    page = personal.why_page({"home": "A", "away": "B"})
    assert "No expected-goals figure" in page["xg"]
    assert "No recent-form record" in page["form"]
    assert "No specific risk" in page["risk"]


# ---------------------------------------------------------------- 6. head-to-head league
def test_head_to_head_shows_losses_and_refuses_to_invent_ours():
    out = personal.head_to_head_league(
        {"n": 100, "correct": 63, "exact": 8},
        {"n": 100, "result_pct": 55.0, "exact_pct": 5.0})
    assert out["rdk_bets"]["losses"] == 37
    assert out["rdk_bets"]["result_pct"] == 63.0
    assert out["bookmakers"]["losses"] == 45
    assert out["ricardos_bets"]["available"] is False
    assert out["ricardos_bets"]["note"] == \
        "Ricardo's BETS record not available in RDK — not invented."


def test_head_to_head_uses_supplied_ours_record():
    out = personal.head_to_head_league(
        {"n": 10, "correct": 6, "exact": 1},
        {"n": 10, "correct": 5, "exact": 0},
        {"n": 20, "correct": 14, "exact": 3})
    assert out["ricardos_bets"]["losses"] == 6
    assert out["ricardos_bets"]["exact_pct"] == 15.0


# ---------------------------------------------------------------- 7. ghost bettors
def test_ghost_bettors_five_personas_1000_each(fake_store):
    ghosts = personal.ghost_bettors()
    assert [g["name"] for g in ghosts] == \
        ["Walters", "Safe", "Value-chaser", "Trap-player", "Form-only"]
    assert all(g["bankroll"] == 1000.0 and g["paper_only"] for g in ghosts)


def test_ghost_pick_rules():
    cands = [
        _cand(fixture_id="a", key="o15", probability=0.78, book_odds=1.40),
        _cand(fixture_id="b", key="btts_y", probability=0.55, book_odds=2.20),
        _cand(fixture_id="c", key="1X", probability=0.82, book_odds=1.30,
              sharp_prob=0.50),  # trap: sharp disagrees by 30+ points
    ]
    walters = personal.ghost_pick("Walters", cands)
    assert walters["pick"]["fixture_id"] == "b"  # 0.55 x 2.20 - 1 = +21% edge
    safe = personal.ghost_pick("Safe", cands)
    assert safe["pick"]["fixture_id"] == "c"  # highest prob on proved market
    value = personal.ghost_pick("Value-chaser", cands)
    assert value["pick"]["fixture_id"] == "b"  # 0.55*2.20-1 = +0.21 edge
    trap = personal.ghost_pick("Trap-player", cands)
    assert trap["pick"]["fixture_id"] == "c" and trap["action"] == "fade"
    assert personal.ghost_pick("Form-only", cands)["pick"]["fixture_id"] == "c"
    assert personal.ghost_pick("Safe", [])["pick"] is None
    assert personal.ghost_pick("Nobody", cands)["pick"] is None


def test_ghost_bankrolls_track_profit(fake_store):
    assert personal.ghost_record("Safe", "f1", "Over 1.5", 20.0, 1.50)["accepted"] is True
    personal.ghost_settle("Safe", "f1", won=True)
    row = next(g for g in personal.ghost_bankrolls() if g["persona"] == "Safe")
    assert row["bankroll"] == 1010.0
    assert row["profit"] == 10.0
    assert row["roi_pct"] == 1.0
    assert personal.ghost_record("Nobody", "f1", "x", 10.0, 1.5)["accepted"] is False


# ---------------------------------------------------------------- 8. predicted lineups
def _history():
    base = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K"]
    return [
        {"date": "2026-12-01", "players": base + ["L"], "injured": []},
        {"date": "2026-12-03", "players": base + ["M"], "injured": []},
        {"date": "2026-12-06", "players": base + ["L"], "injured": ["L"]},
    ]


def test_predicted_lineup_from_real_history():
    out = personal.predicted_lineup("Arsenal", _history())
    assert out["xi"] is not None and len(out["xi"]) == 11
    assert out["xi"] == ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K"]
    assert "L" not in out["xi"]  # injured, left out
    assert "M" not in out["xi"]  # only picked once; the 11 regulars outrank it


def test_predicted_lineup_thin_history_says_no_data():
    out = personal.predicted_lineup("Arsenal", _history()[:1])
    assert out["xi"] is None
    assert out["note"].startswith("no lineup data")


def test_lineup_self_check_scores_and_logs(fake_store):
    out = personal.self_check(["A", "B", "C"], ["A", "B", "D"], team="Arsenal")
    assert out["correct"] == 2
    assert out["missed"] == ["C"]
    assert len(fake_store[personal.LINEUP_CHECKS_FILE]) == 1


# ---------------------------------------------------------------- 9. personal front page
def test_personal_frontpage_default_without_profile():
    out = personal.personal_frontpage(None, [_fx(), _fx(id="f2", start_time="2026-12-09T18:00:00+00:00")])
    assert out["personalised"] is False
    assert "No profile yet" in out["note"]
    assert out["fixtures"][0]["id"] == "f2"


def test_personal_frontpage_followed_teams_first_and_safe_filter():
    fixtures = [_fx(), _fx(id="f2", home="Wolves", away="Burnley", confidence=55)]
    out = personal.personal_frontpage(
        {"teams": ["Wolves"], "risk": "safe"}, fixtures)
    assert out["personalised"] is True
    assert out["fixtures"] == [] or all(
        f.get("confidence", 100) >= 70 for f in out["fixtures"])
    assert "safe style hides" in out["order_reason"]


# ---------------------------------------------------------------- 10/11. nav data, today, by day
def test_nav_data_counts():
    from datetime import date
    today = date.today().isoformat()
    live = [{"state": "in"}, {"state": "post"}, {"state": "in"}]
    out = appnav.nav_data([_fx(start_time=f"{today}T20:00:00+00:00")], live, {"legs": [1, 2], "status": "safe acca"}, brief_ready=True)
    assert out["tabs"]["today"]["count"] == 1
    assert out["tabs"]["live"]["count"] == 2
    assert out["tabs"]["acca"]["legs"] == 2
    assert out["tabs"]["ai"]["brief_ready"] is True


def test_today_games_pinned_first(fake_store):
    appnav.pin_team("Chelsea")
    fixtures = [_fx(id="f1"), _fx(id="f2", home="Wolves", away="Burnley")]
    out = appnav.today_games(fixtures, day="2026-12-09")
    assert out["count"] == 2
    assert out["games"][0]["home"] == "Arsenal"  # Arsenal v Chelsea: Chelsea pinned
    assert out["pinned_first"] is True


def test_games_by_day_groups_by_sport():
    fixtures = [_fx(), _fx(id="f2", sport="basketball", home="Lakers", away="Celtics")]
    out = appnav.games_by_day(fixtures, "2026-12-09")
    assert out["count"] == 2
    assert set(out["by_sport"]) == {"football", "basketball"}
    assert appnav.games_by_day(fixtures, "2026-12-10")["count"] == 0


# ---------------------------------------------------------------- 12. search
def test_search_teams_and_fighters():
    teams = ["Arsenal", "Aston Villa", "Chelsea"]
    assert appnav.search_teams("arse", teams) == ["Arsenal"]
    assert appnav.search_teams("VILLA", teams) == ["Aston Villa"]
    assert appnav.search_teams("", teams) == []
    fighters = [{"name": "Tyson Fury"}, {"name": "Oleksandr Usyk"}]
    assert appnav.search_fighters("usyk", fighters) == [{"name": "Oleksandr Usyk"}]


# ---------------------------------------------------------------- 13. filters persist
def test_filters_save_and_load(fake_store):
    assert appnav.load_filters() == {}
    saved = appnav.save_filters({"sport": "football", "min_confidence": 70})
    assert appnav.load_filters() == saved
    with pytest.raises(ValueError):
        appnav.save_filters("not a dict")


# ---------------------------------------------------------------- 14. refresh status
def test_refresh_status_from_hub():
    hub = {"loaded": True, "loaded_at": "2026-12-09T10:00:00+00:00", "refreshing": False}
    out = appnav.refresh_status(hub=hub, live_view={"live": 3, "events": []})
    assert out == {"last_updated": "2026-12-09T10:00:00+00:00", "live_now": 3,
                   "state": "live", "refreshing": False}
    out = appnav.refresh_status(hub={"loaded": False, "loaded_at": None, "refreshing": True},
                                live_view={"events": [{"state": "in"}]})
    assert out["state"] == "updating…"
    assert out["live_now"] == 1


# ---------------------------------------------------------------- 15. thin game card
def test_game_card_shape_matches_frontend():
    card = appnav.game_card(_fx(score_home=2, score_away=1))
    assert card["shape"] == "thin-card"
    assert card["home_initials"] == "ARS"  # single word -> first 3 letters, as in app.js
    assert card["away_initials"] == "CHE"
    assert card["score"] == "2-1"
    assert card["pick"] == "Arsenal" and card["confidence"] == 72
    assert card["predicted_score"] == "2-1"
    assert card["chips"]["btts_pct"] == 58
    assert card["chips"]["home_pct"] == 55
    assert card["chips"]["over25_pct"] == 55


def test_game_card_single_word_initials_and_missing_chips():
    card = appnav.game_card(_fx(home="Liverpool", away="Everton"))
    assert card["home_initials"] == "LIV"
    card2 = appnav.game_card({"home": "A", "away": "B"})
    assert card2["chips"] == {}
    assert card2["pick"] is None


# ---------------------------------------------------------------- 16. pins
def test_pin_unpin(fake_store):
    assert appnav.pin_team("Arsenal") == ["Arsenal"]
    assert appnav.pin_team("Arsenal") == ["Arsenal"]
    assert appnav.pinned_teams() == ["Arsenal"]
    assert appnav.unpin_team("Arsenal") == []


# ---------------------------------------------------------------- 17. quick peek
def test_quick_peek_found_and_missing():
    peek = appnav.quick_peek("f1", [_fx(biggest_risk="Saka may be rested")])
    assert peek["found"] is True
    assert peek["pick"] == "Arsenal" and peek["predicted_score"] == "2-1"
    assert peek["biggest_risk"] == "Saka may be rested"
    missing = appnav.quick_peek("zzz", [_fx()])
    assert missing["found"] is False
    assert "not loaded" in missing["note"]


# ---------------------------------------------------------------- 18. position
def test_save_and_last_position(fake_store):
    assert appnav.last_position()["view"] is None
    pos = appnav.save_position("today", "f1")
    assert pos["view"] == "today" and pos["fixture_id"] == "f1"
    assert appnav.last_position()["view"] == "today"


# ---------------------------------------------------------------- 19. home screen help
def test_home_screen_help_is_private_plain_english():
    help_ = appnav.home_screen_help()
    assert help_["private"] is True
    assert "no public link" in help_["note"]
    assert any("Add to Home Screen" in s for s in help_["ios"])
    assert any("Add to Home screen" in s for s in help_["android"])
    assert "http" not in str(help_)


# ---------------------------------------------------------------- 20. voice nav
@pytest.mark.parametrize("said,target", [
    ("show today's games", "today"), ("open acca", "acca"),
    ("live scores please", "live"), ("show me the calendar", "calendar"),
    ("ask the AI", "ai"), ("open settings", "more"),
])
def test_voice_nav_targets(said, target):
    assert appnav.voice_nav(said)["target"] == target


def test_voice_nav_unknown():
    out = appnav.voice_nav("play some music")
    assert out["target"] is None
    assert "not recognised" in out["note"]


# ---------------------------------------------------------------- 21. skipped — colours stay the same
def test_no_theme_function_or_picker():
    assert not hasattr(appnav, "theme")
    source = Path(appnav.__file__).read_text()
    assert "def theme" not in source
    assert "theme picker" not in source.lower().replace(
        "no theme picker", "").replace("no\n# theme() palette function", "")


# ---------------------------------------------------------------- section buttons (§12)
def test_section_buttons_all_nine_sections():
    specs = appnav.section_buttons()
    assert set(specs) == {"today", "calendar", "live", "acca", "ai", "godmode",
                          "zeus", "helix", "analysis", "boxing"}
    for section, spec in specs.items():
        assert spec["id"] == section
        assert len(spec["buttons"]) >= 3
        kinds = {b["filter"]["kind"] for b in spec["buttons"]}
        assert kinds <= set(appnav.FILTER_KINDS)
        assert "all" in kinds  # every section has a Show-all reset


def test_section_buttons_large_and_no_recolour():
    specs = appnav.section_buttons()
    for spec in specs.values():
        for button in spec["buttons"]:
            assert button["size"] == "large"
            assert button["tap_target_px"] >= 48
            assert "color" not in str(button).lower()
            assert "colour" not in str(button).lower()
            assert button["filter"]["kind"] in appnav.FILTER_KINDS


def test_section_buttons_built_from_real_lists():
    specs = appnav.section_buttons(leagues=["Bundesliga"], sports=["tennis"])
    today_labels = [b["label"] for b in specs["today"]["buttons"]]
    assert "Bundesliga" in today_labels
    assert "Premier League" not in today_labels
    calendar_labels = [b["label"] for b in specs["calendar"]["buttons"]]
    assert "Tennis" in calendar_labels


def test_apply_filter_league_keeps_only_that_league():
    fixtures = [_fx(), _fx(id="f2", league="La Liga", home="Real Madrid", away="Barcelona")]
    kept = appnav.apply_filter("today", {"kind": "league", "value": "La Liga"}, fixtures)
    assert [f["id"] for f in kept] == ["f2"]
    assert appnav.apply_filter("today", {"kind": "league", "value": "la liga"}, fixtures)[0]["id"] == "f2"


def test_apply_filter_confidence_percent_and_probability():
    fixtures = [_fx(confidence=72), _fx(id="f2", confidence=55)]
    assert [f["id"] for f in appnav.apply_filter(
        "ai", {"kind": "confidence", "value": 70}, fixtures)] == ["f1"]
    cands = [_cand(fixture_id="a", probability=0.82), _cand(fixture_id="b", probability=0.65)]
    assert [c["fixture_id"] for c in appnav.apply_filter(
        "godmode", {"kind": "confidence", "value": 0.70}, cands)] == ["a"]


def test_apply_filter_market_candidates_and_fixtures():
    cands = [_cand(fixture_id="a", key="o15"),
             _cand(fixture_id="b", key="btts_y"),
             _cand(fixture_id="c", key="1X")]
    assert [c["fixture_id"] for c in appnav.apply_filter(
        "acca", {"kind": "market", "value": "over15"}, cands)] == ["a"]
    assert [c["fixture_id"] for c in appnav.apply_filter(
        "acca", {"kind": "market", "value": "double_chance"}, cands)] == ["c"]
    fixtures = [_fx(), _fx(id="f2", btts_pct=None, over25_pct=None, under25_pct=None, probs={})]
    assert [f["id"] for f in appnav.apply_filter(
        "today", {"kind": "market", "value": "btts"}, fixtures)] == ["f1"]


def test_apply_filter_sport_and_show_all():
    fixtures = [_fx(), _fx(id="f2", sport="basketball", home="Lakers", away="Celtics")]
    assert [f["id"] for f in appnav.apply_filter(
        "live", {"kind": "sport", "value": "basketball"}, fixtures)] == ["f2"]
    assert len(appnav.apply_filter("live", {"kind": "all", "value": None}, fixtures)) == 2


def test_apply_filter_every_section_button_filters():
    fixtures = [_fx(), _fx(id="f2", sport="basketball", league="NBA",
                           home="Lakers", away="Celtics", confidence=85)]
    cands = [_cand(fixture_id="a", key="o15", probability=0.82)]
    specs = appnav.section_buttons(leagues=["Premier League", "NBA"],
                                   sports=["football", "basketball"])
    for section, spec in specs.items():
        for button in spec["buttons"]:
            rows = appnav.apply_filter(section, button["filter"], fixtures + cands)
            assert isinstance(rows, list)
            assert all(isinstance(r, dict) for r in rows)


def test_apply_filter_rejects_unknown_section_kind_market():
    with pytest.raises(ValueError):
        appnav.apply_filter("nope", {"kind": "all"}, [_fx()])
    with pytest.raises(ValueError):
        appnav.apply_filter("today", {"kind": "weather"}, [_fx()])
    with pytest.raises(ValueError):
        appnav.apply_filter("today", {"kind": "market", "value": "corners"}, [_fx()])
    with pytest.raises(ValueError):
        appnav.apply_filter("today", {"kind": "confidence", "value": "high"}, [_fx()])


# ---------------------------------------------------------------- 22. widget data
def test_widget_data():
    live = [{"home": "A", "away": "B", "score_home": 1, "score_away": 0,
             "clock": "67'", "state": "in"}]
    out = appnav.widget_data([_fx(), _fx(id="f2", confidence=85)], live,
                             {"status": "safe acca"})
    assert out["safest_pick"]["confidence"] == 85
    assert out["live_now"] == 1
    assert out["live_scores"][0]["score"] == "1-0"
    assert out["acca_status"] == "safe acca"
    assert appnav.widget_data([], [], None)["safest_pick"] is None


# ---------------------------------------------------------------- 23. calendar events
def test_calendar_events_only_user_teams_and_with_prediction():
    events = appnav.calendar_events([_fx(), _fx(id="f2", home="Wolves", away="Burnley")],
                                    user_teams=["Arsenal"])
    assert len(events) == 1
    assert events[0]["title"].startswith("Arsenal v Chelsea")
    assert "2-1" in events[0]["description"]
    assert "No live video" in events[0]["description"]
    assert appnav.calendar_events([{"home": "A", "away": "B"}]) == []  # no kick-off


# ---------------------------------------------------------------- 24. where to watch
def test_where_to_watch_known_and_unknown():
    known = appnav.where_to_watch(_fx())
    assert known["broadcaster"].startswith("Sky Sports")
    assert known["live_video_in_app"] is False
    assert "No live video" in known["note"]
    unknown = appnav.where_to_watch({"home": "A", "away": "B", "league": "Obscure Cup"})
    assert unknown["broadcaster"] == "broadcaster not listed for this league"


# ---------------------------------------------------------------- 25. private API key
def test_private_api_key_status_never_returns_value(monkeypatch):
    monkeypatch.setenv("RDK_PRIVATE_API_KEY", "secret-value")
    monkeypatch.delenv("RDK_PRIVATE_API_KEY_SHA256", raising=False)
    status = appnav.private_api_key_status()
    assert status["key_set"] is True
    assert "secret-value" not in str(status)
    assert appnav.api_key_auth("secret-value") is True
    assert appnav.api_key_auth("wrong") is False


def test_private_api_key_auth_against_hash(monkeypatch):
    digest = hashlib.sha256(b"my-key").hexdigest()
    monkeypatch.setenv("RDK_PRIVATE_API_KEY_SHA256", digest)
    monkeypatch.delenv("RDK_PRIVATE_API_KEY", raising=False)
    assert appnav.api_key_auth("my-key") is True
    assert appnav.api_key_auth("other") is False
    assert appnav.api_key_auth("") is False


def test_private_api_key_unset(monkeypatch):
    monkeypatch.delenv("RDK_PRIVATE_API_KEY", raising=False)
    monkeypatch.delenv("RDK_PRIVATE_API_KEY_SHA256", raising=False)
    assert appnav.private_api_key_status()["key_set"] is False
    assert appnav.api_key_auth("anything") is False


# ---------------------------------------------------------------- 26. auto-backup
def test_backup_status_and_run(monkeypatch, fake_store):
    fake_store["locked_predictions.json"] = {"f1": {}, "f2": {}}
    fake_store["lessons.json"] = [{"reason": "wrongWinner"}]
    fake_store["paper_bankroll.json"] = {"balance": 1000, "bets": [{"a": 1}], "daily": {}}
    monkeypatch.setattr(appnav.storage, "read",
                        lambda name, default: fake_store.get(name, default))
    monkeypatch.setattr(appnav.storage, "write",
                        lambda name, value: fake_store.__setitem__(name, value))
    assert appnav.backup_status()["last_backup"] is None
    out = appnav.run_backup(force=True)
    assert out["backed_up"] is True
    assert out["counts"] == {"locks": 2, "lessons": 1, "bankroll": 1}
    assert out["rows_backed_up"] == 4
    assert fake_store["backup_locked_predictions.json"] == {"f1": {}, "f2": {}}
    assert appnav.backup_status()["last_backup"] == out["at"]
    assert appnav.run_backup()["backed_up"] is False  # under an hour old


# ---------------------------------------------------------------- 27. share card
def test_share_card_private_no_public_link():
    card = appnav.share_card(_fx())
    assert card["title"] == "Arsenal v Chelsea"
    assert card["predicted_score"] == "2-1"
    assert card["confidence"] == 72
    assert "no public link" in card["note"]
    assert "http" not in str(card)
