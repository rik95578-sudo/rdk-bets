"""Tests for §18 money layer: God Mode Value filter, closing-line
tracking, Quarter-Kelly stakes, God Mode X, acca builder, Predict best
bet, live in-play value, paper profit tracker, and the /api/money
routes. Paper only — no real bets, no network, no disk."""

import pytest
from fastapi.testclient import TestClient

from app import context_learn, money
from app.main import create_app
from app.personal import PaperBankroll


# ------------------------------------------------------------------ fixtures
def _pick(**over):
    base = {"fixture_id": "fx1", "selection": "Arsenal to win", "key": "home",
            "market": "Match winner", "probability": 0.80,
            "best_odds": 1.50, "book_odds": 1.45, "fair_odds": 1.25,
            "home": "Arsenal", "away": "Liverpool", "sport": "football"}
    base.update(over)
    return base


@pytest.fixture
def cl_store(monkeypatch):
    store = {}

    def _read(name, default):
        return store.get(name, default)

    def _write(name, value):
        store[name] = value

    monkeypatch.setattr(context_learn, "_read", _read)
    monkeypatch.setattr(context_learn, "_write", _write)
    return store


@pytest.fixture
def client(monkeypatch, cl_store):
    monkeypatch.setattr("app.personal._read", lambda n, d: {})
    monkeypatch.setattr("app.personal._write", lambda n, v: None)
    return TestClient(create_app(load_data=False, access_key=""))


# ------------------------------------------------------------------ 1. value filter
def test_value_filter_keeps_only_10pct_edge():
    out = money.value_picks([
        _pick(selection="A", probability=0.80, best_odds=1.50),   # edge 20%
        _pick(selection="B", probability=0.60, best_odds=1.50),   # edge -10%
        _pick(selection="C", probability=0.80, best_odds=None, book_odds=None),
    ])
    assert [p["selection"] for p in out["picks"]] == ["A"]
    assert out["picks"][0]["edge"] == 0.20
    assert out["picks"][0]["kelly_units"] > 0
    assert out["picks"][0]["kelly_stake_gbp"] == round(out["picks"][0]["kelly_units"] * 10, 2)
    excluded = {e["selection"]: e["reason"] for e in out["excluded"]}
    assert "under the 10% value bar" in excluded["B"]
    assert "No book price" in excluded["C"]


def test_value_filter_no_price_means_no_value_claim():
    out = money.value_picks([_pick(best_odds=None, book_odds=None)])
    assert out["picks"] == []
    assert len(out["excluded"]) == 1


# ------------------------------------------------------------------ kelly
def test_kelly_stake_units_and_pounds():
    stake = money.kelly_stake(0.60, 2.00)
    assert stake["units"] == 0.05  # quarter-kelly: full 0.20 -> 0.05 units
    assert stake["stake_gbp"] == 0.50
    assert stake["edge"] == 0.20


def test_kelly_stake_zero_with_no_edge_or_no_price():
    assert money.kelly_stake(0.40, 2.00)["units"] == 0.0
    assert money.kelly_stake(0.60, None)["units"] == 0.0
    assert money.kelly_stake(0.60, None)["stake_gbp"] == 0.0


def test_kelly_stake_capped_at_quarter_kelly_ceiling():
    # Quarter-Kelly on a fraction can never exceed 0.25 units; the ZEUS
    # 2.5u cap is the parameter, 0.25 is the effective ceiling.
    stake = money.kelly_stake(0.95, 5.00)
    assert stake["units"] == 0.23
    assert stake["stake_gbp"] == 2.30
    assert stake["units"] <= 0.25


# ------------------------------------------------------------------ 2. closing line
def test_clv_record_and_report_by_market_and_league(cl_store):
    money.record_closing("fx1", "Match winner", "Arsenal", 1.80, 1.70, league="Premier League")
    money.record_closing("fx2", "Match winner", "Chelsea", 1.50, 1.60, league="Premier League")
    money.record_closing("fx3", "Over 2.5", "Over", 2.10, 2.00, league="La Liga")
    report = money.clv_report()
    assert report["n"] == 3
    assert report["beat_close_pct"] == round(100.0 * 2 / 3, 1)
    assert report["by_market"]["Match winner"]["n"] == 2
    leagues = {row["league"]: row for row in report["by_league"]}
    assert leagues["Premier League"]["n"] == 2
    assert leagues["Premier League"]["beat_close_pct"] == 50.0
    assert leagues["La Liga"]["beat_close_pct"] == 100.0


def test_clv_empty_state_claims_nothing(cl_store):
    report = money.clv_report()
    assert report["n"] == 0
    assert report["beat_close_pct"] is None
    assert report["avg_clv_pct"] is None
    assert report["by_league"] == []


def test_clv_bad_prices_refused(cl_store):
    assert money.record_closing("fx1", "Match winner", "Arsenal", None, 1.70)["recorded"] is False
    assert money.clv_report()["n"] == 0


# ------------------------------------------------------------------ 4. god mode X
def _x_pick(**over):
    base = _pick(probability=0.80, best_odds=1.50, form_agree=True,
                 lineup_known=True, sharp_prob=0.81, teacher_approved=True)
    base.update(over)
    return base


def test_godmode_x_passes_all_six_checks():
    out = money.godmode_x_money([_x_pick()], teacher_status={"paused": []})
    assert out["status"] == "god mode x"
    assert len(out["picks"]) == 1
    assert out["picks"][0]["kelly_stake_gbp"] > 0
    assert all(c["passed"] for c in out["picks"][0]["checks"].values())


def test_godmode_x_empty_when_any_check_fails():
    out = money.godmode_x_money([
        _x_pick(selection="No value", best_odds=1.20),          # edge -4%
        _x_pick(selection="No lineups", lineup_known=False),
        _x_pick(selection="Sharp disagrees", sharp_prob=0.72),
    ], teacher_status={"paused": []})
    assert out["status"].startswith("no X today")
    assert out["picks"] == []
    failed = {m["selection"]: m["failed_checks"] for m in out["near_misses"]}
    assert "value_10" in failed["No value"]
    assert "lineups_known" in failed["No lineups"]
    assert "sharp_money" in failed["Sharp disagrees"]


def test_godmode_x_capped_at_two_picks():
    out = money.godmode_x_money([_x_pick(fixture_id=f"fx{i}", selection=f"P{i}")
                                 for i in range(4)], teacher_status={"paused": []})
    assert len(out["picks"]) == 2


def test_godmode_x_teacher_paused_model_drops_pick():
    out = money.godmode_x_money(
        [_x_pick(source_model="Momentum")],
        teacher_status={"paused": [{"model": "Momentum"}]})
    assert out["picks"] == []
    assert out["status"].startswith("no X today")


# ------------------------------------------------------------------ 5. acca builder
def test_acca_two_leg_safe_combined_prob_and_fair_odds():
    out = money.build_acca([
        _pick(selection="Over 1.5", key="o15", probability=0.80, best_odds=1.30),
        _pick(selection="1X", key="1X", probability=0.85, best_odds=1.25, fixture_id="fx2"),
    ])
    assert out["combined_prob"] == 0.68
    assert out["combined_fair_odds"] == 1.47
    assert out["combined_book_odds"] == 1.62
    assert out["ev"] == round(0.68 * 1.62 - 1.0, 4)
    assert out["safe"] is True
    assert out["status"] == "safe acca"


def test_acca_eight_leg_btts_warns_with_the_maths():
    legs = [_pick(selection=f"BTTS {i}", key="btts_y", probability=0.54,
                  best_odds=1.80, fixture_id=f"fx{i}") for i in range(8)]
    out = money.build_acca(legs)
    assert out["combined_prob"] == round(0.54 ** 8, 4)
    assert out["combined_prob"] < 0.01
    assert any("0.7%" in w or "about 0.7" in w for w in out["warnings"])
    assert any("under 5%" in w for w in out["warnings"])
    assert out["safe"] is False


def test_acca_no_book_odds_means_no_ev():
    out = money.build_acca([
        _pick(key="o15", probability=0.80, best_odds=None, book_odds=None),
        _pick(key="1X", probability=0.80, best_odds=None, book_odds=None, fixture_id="fx2"),
    ])
    assert out["combined_book_odds"] is None
    assert out["ev"] is None
    assert out["combined_prob"] == 0.64


def test_acca_leg_without_probability_is_refused():
    out = money.build_acca([_pick(probability=None)])
    assert out["legs"] == []
    assert out["refused"][0]["reason"].startswith("No probability")


def test_safe_acca_from_candidates_uses_proved_rules():
    out = money.safe_acca_from_candidates([
        _pick(selection="Over 1.5", key="o15", probability=0.80),
        _pick(selection="1X", key="1X", probability=0.82, fixture_id="fx2"),
    ])
    assert out["status"] == "safe acca"
    assert len(out["legs"]) == 2


# ------------------------------------------------------------------ 6. best bet
def _prediction():
    return {"home": "Arsenal", "away": "Liverpool",
            "outcomes": [{"key": "home", "label": "Arsenal", "probability": 0.46},
                         {"key": "draw", "label": "Draw", "probability": 0.28},
                         {"key": "away", "label": "Liverpool", "probability": 0.26}],
            "markets": [
                {"key": "o15", "label": "Goals 1.5",
                 "selections": [{"label": "Over 1.5 goals", "probability": 0.80},
                                {"label": "Under 1.5 goals", "probability": 0.20}]},
                {"key": "btts", "label": "Both teams to score",
                 "selections": [{"label": "BTTS: Yes", "probability": 0.55},
                                {"label": "BTTS: No", "probability": 0.45}]},
            ]}


def test_best_bet_names_max_edge_market():
    out = money.best_bet(_prediction(), book={"home": 2.40, "Over 1.5 goals": 1.30})
    # Arsenal edge 0.46*2.40-1 = 10.4%; Over 1.5 edge 0.80*1.30-1 = 4%
    assert out["best"]["selection"] == "Arsenal"
    assert out["best"]["edge"] == 0.104
    assert out["best"]["kelly_units"] > 0
    assert out["status"] == "best value bet on this game"


def test_best_bet_no_book_prices_is_honest():
    out = money.best_bet(_prediction(), book={})
    assert out["best"] is None
    assert "no book prices" in out["status"]
    assert out["highest_probability"]["selection"] == "Over 1.5 goals"


def test_best_bet_below_edge_bar_is_no_value():
    out = money.best_bet(_prediction(), book={"home": 2.20, "Over 1.5 goals": 1.25})
    assert out["best"] is None
    assert "no value on this game" in out["status"]


# ------------------------------------------------------------------ 7. in-play value
def _goal_event():
    return {"type": "goal", "home": "Arsenal", "away": "Liverpool",
            "score": "1-0", "clock": "23'"}


def test_inplay_goal_flags_now_value():
    # Before the goal: 0.60 x 1.50 - 1 = -10% (no value). After a home
    # goal the home win probability re-prices well above the value bar.
    pick = _pick(probability=0.60, best_odds=1.50)
    out = money.inplay_value(_goal_event(), [pick])
    assert out["status"] == "re-priced"
    flag = out["flags"][0]
    assert flag["value_flag"] == "now value"
    assert flag["after_probability"] > flag["before_probability"]
    assert "goal" in flag["moved_by"]


def test_inplay_goal_flags_no_longer_value_when_probability_falls():
    # Away pick at 60% @ 1.75 (edge 5%). Two early home goals re-price
    # the away win well below the edge bar.
    pick = _pick(key="away", selection="Liverpool to win", probability=0.60,
                 best_odds=1.75)
    event = {"type": "goal", "home": "Arsenal", "away": "Liverpool",
             "score": "2-0", "clock": "23'"}
    out = money.inplay_value(event, [pick])
    assert out["flags"][0]["value_flag"] == "no longer value"
    assert out["flags"][0]["before_edge"] == 0.05
    assert out["flags"][0]["after_edge"] < 0.035


def test_inplay_red_card_and_injury_are_labelled_not_in_feed():
    for etype in ("red_card", "injury"):
        out = money.inplay_value({"type": etype, "home": "Arsenal", "away": "Liverpool"}, [_pick()])
        assert out["status"] == "not in this feed"
        assert out["flags"] == []


def test_inplay_finished_game_is_not_re_priced():
    out = money.inplay_value({"type": "finished", "home": "Arsenal", "away": "Liverpool",
                              "score": "2-1"}, [_pick()])
    assert "finished" in out["status"]
    assert out["flags"] == []


# ------------------------------------------------------------------ 8. paper profit
def _bankroll_with_bets():
    bank = PaperBankroll(balance=1000.0)
    bank.record_bet("fx1", "Arsenal to win", 0.60, 2.00, market="Match winner")
    bank.record_bet("fx2", "Over 1.5 goals", 0.80, 1.30, market="Goals 1.5")
    bank.settle_bet("fx1", True, selection="Arsenal to win")
    bank.settle_bet("fx2", False, selection="Over 1.5 goals")
    return bank


def test_paper_profit_week_by_week_with_losses_visible():
    out = money.paper_profit(_bankroll_with_bets())
    assert out["paper_only"] is True
    assert out["bets_settled"] == 2
    assert out["won"] == 1 and out["lost"] == 1
    assert out["win_rate_pct"] == 50.0
    assert len(out["by_week"]) == 1
    assert out["by_week"][0]["n"] == 2
    assert out["losses"][0]["selection"] == "Over 1.5 goals"
    assert out["by_market"][0]["market"] in ("Goals 1.5", "Match winner")


def test_paper_profit_empty_state_claims_nothing():
    out = money.paper_profit(PaperBankroll(balance=1000.0))
    assert out["bets_settled"] == 0
    assert out["win_rate_pct"] is None
    assert out["by_week"] == []
    assert out["profit_gbp"] == 0.0


def test_record_paper_pick_refuses_no_edge():
    bank = PaperBankroll(balance=1000.0)
    out = money.record_paper_pick("fx1", "Arsenal to win", 0.40, 2.00, bankroll=bank)
    assert out["accepted"] is False
    assert "No Quarter-Kelly edge" in out["reason"]


def test_record_and_settle_paper_pick_moves_balance():
    bank = PaperBankroll(balance=1000.0)
    rec = money.record_paper_pick("fx1", "Arsenal to win", 0.60, 2.00,
                                  market="Match winner", bankroll=bank)
    assert rec["accepted"] is True
    assert rec["stake"] == 0.50
    settled = money.settle_paper_pick("fx1", True, selection="Arsenal to win", bankroll=bank)
    assert settled["status"] == "won"
    assert settled["profit"] == 0.50
    assert money.paper_profit(bank)["profit_gbp"] == 0.50


# ------------------------------------------------------------------ routes
def test_money_routes_live(client):
    assert client.get("/api/money").status_code == 200
    assert client.get("/api/money/value").status_code == 200
    assert client.get("/api/money/clv").status_code == 200
    assert client.get("/api/money/x").status_code == 200
    assert client.get("/api/money/acca/safe").status_code == 200
    assert client.get("/api/money/paper").status_code == 200


def test_money_route_acca_and_clv_post(client):
    acca = client.post("/api/money/acca", json={"picks": [
        {"selection": "Over 1.5", "key": "o15", "probability": 0.80, "best_odds": 1.30},
        {"selection": "1X", "key": "1X", "probability": 0.85, "best_odds": 1.25},
    ]}).json()
    assert acca["combined_prob"] == 0.68
    assert acca["safe"] is True
    clv = client.post("/api/money/clv", json={
        "fixture_id": "fx1", "market": "Match winner", "selection": "Arsenal",
        "model_price": 1.80, "closing_price": 1.70, "league": "Premier League"}).json()
    assert clv["recorded"] is True
    assert client.get("/api/money/clv").json()["n"] == 1


def test_money_route_inplay_red_card_is_labelled(client):
    out = client.post("/api/money/inplay", json={
        "event": {"type": "red_card", "home": "Arsenal", "away": "Liverpool"},
        "picks": []}).json()
    assert out["status"] == "not in this feed"


def test_money_route_best_bet_without_loaded_data_is_honest(client):
    resp = client.get("/api/predict/football/fx1/best-bet")
    assert resp.status_code in (404, 422, 503)
