"""GOD MODE rebuild (godmode2) tests. Network-free.

Storage is monkeypatched to in-memory dicts so no files are written.
Teacher status and the live re-price log are monkeypatched the same way.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app import accuracy, godmode2, live_reprice, superbrain, superteacher


# ---------------------------------------------------------------- helpers
def _patch_history(monkeypatch, store):
    monkeypatch.setattr(godmode2, "_read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(godmode2, "_write", lambda name, value: store.__setitem__(name, value))


def _patch_teacher(monkeypatch, paused=None):
    monkeypatch.setattr(superteacher, "status",
                        lambda: {"paused": paused or [], "weights": {}, "runs": 0})


def _strong(**over):
    cand = {"fixture_id": "fx1", "sport": "football", "competition": "La Liga",
            "home": "Sevilla", "away": "Málaga", "market": "Match winner",
            "selection": "Sevilla to win", "key": "home", "probability": 0.85,
            "edge": 0.06, "sharp_prob": 0.84, "teacher_approved": True,
            "form_agree": True, "best_odds": 2.0, "fair_odds": 1.18,
            "locked_before_kickoff": True}
    cand.update(over)
    return cand


# ---------------------------------------------------------------- 1. Levels 1-10
def test_level_10_requires_all_five_agree():
    assert godmode2.score_level(_strong())["level"] == 10
    # Drop exactly one component at a time: never 10 again.
    assert godmode2.score_level(_strong(probability=0.75))["level"] < 10  # model
    assert godmode2.score_level(_strong(edge=0.02))["level"] < 10  # edge
    assert godmode2.score_level(_strong(sharp_prob=0.70))["level"] < 10  # sharp
    assert godmode2.score_level(_strong(teacher_approved=False))["level"] < 10  # teacher
    assert godmode2.score_level(_strong(form_agree=False))["level"] < 10  # form


def test_level_10_rule_states_all_five():
    rule = godmode2.LEVEL_10_RULE
    for phrase in ("80%", "3.5%", "sharp", "Teacher", "form"):
        assert phrase in rule
    assert len(godmode2.LEVEL_CRITERIA) == 10
    assert all(godmode2.LEVEL_CRITERIA[i] for i in range(1, 11))


def test_level_bands_and_floor():
    assert godmode2.score_level({"probability": 0.50})["level"] == 1
    assert godmode2.score_level({"probability": 0.65})["level"] == 1  # 1 point total
    assert godmode2.score_level({"probability": 0.75})["level"] == 2
    assert godmode2.score_level({"probability": 0.85})["level"] == 3
    assert godmode2.score_level(_strong())["points"]["total"] == 10


def test_level_trap_capped_at_2():
    out = godmode2.score_level(_strong(trap=True))
    assert out["level"] == 2
    assert out["trap_capped"] is True
    assert out["capped_reason"]


def test_score_candidates_sorts_strongest_first():
    rows = godmode2.score_candidates([_strong(probability=0.72, fixture_id="fx-low"),
                                      _strong(fixture_id="fx-high")])
    assert rows[0]["fixture_id"] == "fx-high"
    assert rows[0]["level"] == 10


# ---------------------------------------------------------------- 2. Live God Mode
def test_live_rescan_goal_reprices_and_logs(monkeypatch):
    logged = []
    monkeypatch.setattr(live_reprice, "log_reprice",
                        lambda event, before, after: logged.append((event, before, after)))
    pick = {"fixture_id": "fx1", "sport": "football", "home": "Sevilla",
            "away": "Málaga", "key": "home", "probability": 0.75,
            "selection": "Sevilla to win"}
    event = {"type": "goal", "sport": "football", "home": "Sevilla",
             "away": "Málaga", "score": "1-0", "clock": "30'"}
    out = godmode2.live_rescan([event], [pick])
    assert len(out["rescanned"]) == 1
    row = out["rescanned"][0]
    assert row["status"] == "re-priced"
    assert row["after_probability"] > row["before_probability"]
    assert row["after_level"] >= row["before_level"]
    assert len(logged) == 1
    assert logged[0][1]["home"] == pytest.approx(0.75)  # before triple
    assert logged[0][2]["home"] == pytest.approx(row["after_probability"])


def test_live_rescan_red_card_and_injury_not_in_feed():
    pick = {"fixture_id": "fx1", "sport": "football", "home": "Sevilla",
            "away": "Málaga", "key": "home", "probability": 0.75}
    events = [{"type": "red_card", "sport": "football", "home": "Sevilla", "away": "Málaga"},
              {"type": "injury", "sport": "football", "home": "Sevilla", "away": "Málaga"}]
    out = godmode2.live_rescan(events, [pick])
    assert out["rescanned"] == []
    assert len(out["unactionable"]) == 2
    assert all(u["status"] == "not in this feed" for u in out["unactionable"])
    assert all(u["action"].startswith("none") for u in out["unactionable"])


def test_live_rescan_goal_with_no_pick_is_unactionable():
    event = {"type": "goal", "sport": "football", "home": "Real", "away": "Barca",
             "score": "1-0", "clock": "10'"}
    out = godmode2.live_rescan([event], [])
    assert out["unactionable"][0]["status"] == "no pick on this fixture"


# ---------------------------------------------------------------- 3. Sharp Money Radar
def _iso(minutes_ago=0):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()


def test_sharp_move_flags_big_hourly_move():
    out = godmode2.sharp_move(2.0, 0.56, 0.55, _iso(0),
                              previous_pinnacle_prob=0.50, previous_at=_iso(30))
    assert out["flagged"] is True
    assert out["move_flag"] is True
    assert out["move_points"] == pytest.approx(0.06)
    assert out["window_hours"] == pytest.approx(0.5)
    assert out["direction"] == "steam"
    assert "Pinnacle" in out["model_view"]


def test_sharp_move_flags_soft_disagreement():
    out = godmode2.sharp_move(1.80, 0.60, 0.48, _iso(0))
    assert out["flagged"] is True
    assert out["gap_flag"] is True
    assert out["disagreement_points"] == pytest.approx(0.12)
    assert out["direction"] == "steam"
    assert "disagree" in out["model_view"]


def test_sharp_move_quiet_when_agreeing():
    out = godmode2.sharp_move(1.90, 0.55, 0.53, _iso(0),
                              previous_pinnacle_prob=0.54, previous_at=_iso(30))
    assert out["flagged"] is False
    assert out["move_points"] == pytest.approx(0.01)
    assert out["direction"] is None


def test_sharp_move_single_reading_cannot_measure_move():
    out = godmode2.sharp_move(1.90, 0.55, 0.53, _iso(0))
    assert out["move_points"] is None
    assert out["flagged"] is False
    assert "single reading" in out["model_view"]


# ---------------------------------------------------------------- 4. Teacher second opinion + trap
def test_vet_drops_trap_with_reason(monkeypatch):
    _patch_teacher(monkeypatch)
    cand = _strong(sharp_prob=0.50)  # sharp disagrees by 35 points -> trap
    out = godmode2.vet_pick(cand)
    assert out["kept"] is False
    assert out["trap"] is True
    assert "Sharp money disagrees" in (out["drop_reason"] or "")
    assert out["second_opinion"].startswith("The case AGAINST")


def test_vet_drops_paused_teacher_model(monkeypatch):
    _patch_teacher(monkeypatch, paused=[{"model": "dixon_coles"}])
    cand = _strong(source_model="dixon_coles")
    out = godmode2.vet_pick(cand)
    assert out["kept"] is False
    assert "paused" in (out["drop_reason"] or "")


def test_vet_keeps_clean_pick_with_second_opinion(monkeypatch):
    _patch_teacher(monkeypatch)
    out = godmode2.vet_pick(_strong())
    assert out["kept"] is True
    assert out["teacher_approved"] is True
    assert "The case AGAINST Sevilla to win" in out["second_opinion"]


def test_vet_picks_never_silently_keeps_failures(monkeypatch):
    _patch_teacher(monkeypatch)
    out = godmode2.vet_picks([_strong(), _strong(fixture_id="fx2", sharp_prob=0.50),
                              _strong(fixture_id="fx3", probability=0.60)])
    assert len(out["kept"]) == 1
    assert len(out["dropped"]) == 2
    assert all(d["reason"] for d in out["dropped"])


# ---------------------------------------------------------------- 5. God Mode history
def test_history_starts_at_zero(monkeypatch):
    _patch_history(monkeypatch, {})
    hist = godmode2.godmode_history()
    assert hist["overall"]["n"] == 0
    assert hist["overall"]["win_rate"] is None
    assert hist["overall"]["roi_pct"] is None
    assert hist["losses"] == []
    assert hist["by_league"] == [] and hist["by_market"] == []


def test_log_refuses_unlocked_pick(monkeypatch):
    _patch_history(monkeypatch, {})
    out = godmode2.log_godmode_pick(_strong(locked_before_kickoff=False))
    assert out["logged"] is False


def test_grade_godmode_pick_win_rate_and_roi(monkeypatch):
    store = {}
    _patch_history(monkeypatch, store)
    win = godmode2.grade_godmode_pick(_strong(fixture_id="fx-win"), "2-1")
    assert win["graded"] is True and win["record"]["result"] == "won"
    assert win["record"]["profit_units"] == pytest.approx(1.0)  # odds 2.0
    lost = godmode2.grade_godmode_pick(
        _strong(fixture_id="fx-lose", key="o25", market="Goals 2.5"), "1-0")
    assert lost["record"]["result"] == "lost"
    hist = godmode2.godmode_history()
    assert hist["overall"] == {"n": 2, "won": 1, "lost": 1, "win_rate": 50.0,
                               "profit_units": 0.0, "roi_pct": 0.0}
    assert len(hist["losses"]) == 1
    assert hist["losses"][0]["fixture_id"] == "fx-lose"
    assert {row["league"] for row in hist["by_league"]} == {"La Liga"}
    assert {row["market"] for row in hist["by_market"]} == {"Match winner", "Goals 2.5"}


def test_grade_reuses_accuracy_lock(monkeypatch):
    store = {}
    _patch_history(monkeypatch, store)
    locks = {"fx-lock": {"graded": True, "actual_score": "2-1"}}
    monkeypatch.setattr(accuracy, "_read",
                        lambda name, default: locks if name == accuracy.LOCKS_FILE else default)
    out = godmode2.grade_godmode_pick(_strong(fixture_id="fx-lock"), None)
    assert out["graded"] is True
    assert out["record"]["score"] == "2-1"
    assert out["record"]["result"] == "won"


def test_grade_without_any_final_stays_pending(monkeypatch):
    store = {}
    _patch_history(monkeypatch, store)
    monkeypatch.setattr(accuracy, "_read", lambda name, default: {})
    out = godmode2.grade_godmode_pick(_strong(fixture_id="fx-noresult"), None)
    assert out["graded"] is False
    assert godmode2.godmode_history()["overall"]["n"] == 0


# ---------------------------------------------------------------- 6. GOD MODE X
def test_godmode_x_passes_only_all_six(monkeypatch):
    _patch_teacher(monkeypatch)
    out = godmode2.godmode_x([_strong()])
    assert out["status"] == "god mode x"
    assert len(out["picks"]) == 1
    assert out["picks"][0]["tier"] == "GOD MODE X"


def test_godmode_x_no_x_today_when_one_check_fails(monkeypatch):
    _patch_teacher(monkeypatch)
    # Each case fails exactly one X check (sharp gap 0.07 fails agreement
    # without tripping the 0.10 trap bar, so it lands in near_misses).
    for over in ({"edge": 0.02}, {"sharp_prob": 0.78},
                 {"locked_before_kickoff": False}):
        out = godmode2.godmode_x([_strong(**over)])
        assert out["status"] == "no X today", over
        assert out["picks"] == []
        assert out["near_misses"], over
    # A trap pick, and a sub-70% pick, never reach the X checks — the vet
    # drops them first, with the reason named.
    out = godmode2.godmode_x([_strong(sharp_prob=0.50)])
    assert out["status"] == "no X today"
    assert out["near_misses"] == []
    assert len(out["dropped"]) == 1
    assert "Trap flagged" in out["dropped"][0]["reason"]
    out = godmode2.godmode_x([_strong(probability=0.69)])
    assert out["status"] == "no X today"
    assert out["near_misses"] == []
    assert len(out["dropped"]) == 1
    assert "under the 70% floor" in out["dropped"][0]["reason"]


def test_godmode_x_caps_at_two(monkeypatch):
    _patch_teacher(monkeypatch)
    cands = [_strong(fixture_id=f"fx{i}", probability=0.85 - i * 0.01) for i in range(3)]
    out = godmode2.godmode_x(cands)
    assert len(out["picks"]) == 2
    assert out["picks"][0]["probability"] >= out["picks"][1]["probability"]


def test_godmode_x_empty_is_no_x_today(monkeypatch):
    _patch_teacher(monkeypatch)
    out = godmode2.godmode_x([])
    assert out["status"] == "no X today"
    assert out["picks"] == []


# ---------------------------------------------------------------- 7. Time Machine
def _tm_match(day, prob=0.85, hg=2, ag=1, **over):
    m = {"date": day, "fixture_id": f"fx-{day}", "sport": "football",
         "league": "La Liga", "home": "Sevilla", "away": "Málaga",
         "key": "home", "probability": prob, "edge": 0.06, "sharp_prob": 0.84,
         "form_agree": True, "teacher_approved": True, "hg": hg, "ag": ag}
    m.update(over)
    return m


def test_time_machine_no_hindsight(monkeypatch):
    _patch_teacher(monkeypatch)
    matches = [_tm_match("2026-12-01"),
               _tm_match("2026-12-09", prob=0.95, fixture_id="fx-future")]  # after cutoff
    out = godmode2.time_machine("2026-12-05", matches)
    assert out["excluded_future"] == 1
    assert all(p["fixture_id"] != "fx-future" for p in out["picks"])
    assert all(g["date"] <= "2026-12-05" for g in out["graded"])
    assert out["picked"] == 1


def test_time_machine_grades_where_finals_exist(monkeypatch):
    _patch_teacher(monkeypatch)
    matches = [_tm_match("2026-12-01", hg=2, ag=1),
               _tm_match("2026-12-02", hg=0, ag=1, fixture_id="fx-2026-12-02")]
    out = godmode2.time_machine("2026-12-05", matches)
    assert out["graded_n"] == 2
    assert out["win_rate"] == 50.0
    assert {g["won"] for g in out["graded"]} == {True, False}


def test_time_machine_bad_date_rejected():
    with pytest.raises(ValueError):
        godmode2.time_machine("not-a-date", [])


# ---------------------------------------------------------------- 8. God Mode Builder
def test_build_godmode_rules_filter(monkeypatch):
    _patch_teacher(monkeypatch)
    cands = [_strong(fixture_id="fx1"),
             _strong(fixture_id="fx2", competition="Premier League", key="o15",
                     market="Goals 1.5", selection="Over 1.5 goals"),
             _strong(fixture_id="fx3", sport="basketball", home="Lakers", away="Celtics",
                     key="home", selection="Lakers to win"),
             _strong(fixture_id="fx4", probability=0.65)]
    out = godmode2.build_godmode(cands, {"markets": ["home"], "leagues": ["La Liga"],
                                          "min_prob": 0.70, "max_legs": 1, "sport": "football"})
    assert out["count"] == 1
    assert out["picks"][0]["fixture_id"] == "fx1"
    assert out["rules"]["max_legs"] == 1


def test_build_godmode_default_rules_keep_70_floor(monkeypatch):
    _patch_teacher(monkeypatch)
    out = godmode2.build_godmode([_strong(), _strong(fixture_id="fx2", probability=0.65)])
    assert [p["fixture_id"] for p in out["picks"]] == ["fx1"]


# ---------------------------------------------------------------- 9. God Mode for every sport
def _sport_cand(sport, **over):
    cand = {"fixture_id": f"fx-{sport}", "sport": sport, "competition": "NBA",
            "home": "Lakers", "away": "Celtics", "market": "Winner",
            "selection": "Lakers to win", "key": "home", "probability": 0.85,
            "edge": 0.06, "sharp_prob": 0.84, "teacher_approved": True,
            "form_agree": True, "best_odds": 2.0, "fair_odds": 1.18,
            "locked_before_kickoff": True}
    cand.update(over)
    return cand


def test_godmode_for_sport_basketball_ungraded_cap(monkeypatch):
    _patch_teacher(monkeypatch)
    monkeypatch.setattr(superbrain, "brains", lambda: [])
    out = godmode2.godmode_for_sport("basketball", [_sport_cand("basketball")])
    assert out["level_cap"] == 6
    assert out["picks"][0]["level"] == 6
    assert "ungraded" in out["cap_reason"]
    assert out["brain"]["sport"] == "basketball"


def test_godmode_for_sport_proved_brain_full_scale(monkeypatch):
    _patch_teacher(monkeypatch)
    monkeypatch.setattr(superbrain, "brains",
                        lambda: [{"sport": "basketball", "games": 25, "hit_pct": 72.0,
                                  "teams_tracked": 4, "best_teams": []}])
    out = godmode2.godmode_for_sport("basketball", [_sport_cand("basketball")])
    assert out["level_cap"] == 10
    assert out["picks"][0]["level"] == 10


def test_godmode_for_sport_boxing_and_football(monkeypatch):
    _patch_teacher(monkeypatch)
    monkeypatch.setattr(superbrain, "brains", lambda: [])
    boxing = godmode2.godmode_for_sport("boxing", [_sport_cand("boxing")])
    assert boxing["level_cap"] == 6  # ungraded brain, no football logic assumed
    football = godmode2.godmode_for_sport("football", [_strong()])
    assert football["level_cap"] == 10
    assert football["picks"][0]["level"] == 10


def test_godmode_for_sport_unknown(monkeypatch):
    out = godmode2.godmode_for_sport("quidditch", [])
    assert "error" in out
    assert out["picks"] == []


# ---------------------------------------------------------------- 10. Best-odds line shopping
def test_best_odds_best_vs_worst():
    out = godmode2.best_odds({"Pinnacle": 2.10, "Bet365": 1.95, "Sky Bet": 2.00})
    assert out["available"] is True
    assert out["best"] == {"book": "Pinnacle", "odds": 2.10}
    assert out["worst"] == {"book": "Bet365", "odds": 1.95}
    assert out["extra_return_per_unit"] == pytest.approx(0.15)
    assert out["extra_return_pct"] == pytest.approx(7.7)


def test_best_odds_no_prices():
    for prices in ({}, None, {"Pinnacle": None}, []):
        out = godmode2.best_odds(prices)
        assert out["available"] is False
        assert out["message"] == "no book prices for this game"
        assert out["best"] is None


# ---------------------------------------------------------------- 11. Streaks
def _graded(day, result, league="La Liga", market="Match winner", home="Sevilla"):
    return {"fixture_id": f"fx-{day}-{league}-{market}", "league": league,
            "market": market, "home": home, "away": "Málaga",
            "result": result, "graded_at": f"2026-12-{day:02d}T20:00:00+00:00"}


def test_godmode_streaks_hot_and_cold():
    rows = [_graded(1, "won"), _graded(2, "won"), _graded(3, "won"),
            _graded(1, "lost", league="Serie A", market="Goals 2.5"),
            _graded(2, "lost", league="Serie A", market="Goals 2.5"),
            _graded(3, "won", league="Premier League")]
    out = godmode2.godmode_streaks(rows)
    assert {"scope": "league:La Liga", "streak": 3, "n": 3, "type": "hot"} in out["hot"]
    assert {"scope": "market:Goals 2.5", "streak": -2, "n": 2, "type": "cold"} in out["cold"]
    assert out["by_league"]["league:La Liga"]["streak"] == 3
    assert out["graded_n"] == 6


def test_godmode_streaks_empty_is_empty():
    out = godmode2.godmode_streaks([])
    assert out["hot"] == [] and out["cold"] == []
    assert out["graded_n"] == 0


# ---------------------------------------------------------------- 12. Silent God Mode
def test_silent_alerts_only_level10_and_x(monkeypatch):
    _patch_teacher(monkeypatch)
    level10 = {**_strong(), "level": 10}
    level8 = {**_strong(), "level": 8}
    x_pick = {**_strong(), "level": 9, "tier": "GOD MODE X"}
    assert godmode2.silent_alerts(level10)["alert"] is True
    assert godmode2.silent_alerts(x_pick)["alert"] is True
    assert godmode2.silent_alerts(level8) == {
        "alert": False,
        "reason": "Not Level 10 and not GOD MODE X — silent by design."}
    out = godmode2.silent_alerts([level10, level8, x_pick])
    assert len(out["alerts"]) == 2
    assert out["suppressed"] == 1
    assert out["checked"] == 3
