from app import extras


def test_wilson_and_team_matching():
    lo, hi = extras.wilson(78, 100)
    assert 0.68 < lo < 0.78 < hi < 0.86
    assert extras.wilson(0, 0) is None
    assert extras.same_team("Manchester City FC", "Man City") or extras.same_team("Manchester City FC", "Manchester City")
    assert not extras.same_team("Arsenal", "Chelsea")


def test_scanners_filter_by_market_and_threshold():
    cands = [{"market": "Corners", "probability": 0.75, "key": "corners_o95"},
             {"market": "Corners", "probability": 0.6, "key": "corners_o95"},
             {"market": "Goals 2.5", "probability": 0.8, "key": "o25"}]
    out = extras.scanners(cands, 0.7, {"extra_markets": {"corners_o95": {"model": {"hit_rate_70": 0.7, "picks_70": 50}, "baseline": {}, "kept": True}}})
    assert len(out["scanners"]["corners"]) == 1 and len(out["scanners"]["over_under"]) == 1
    assert out["backtest"]["corners_o95"]["interval_70"]


def test_pick_interval_uses_backtest():
    rep = {"result": {"picks_70": 1000, "hit_rate_70": 0.78}, "double_chance_70": {"picks": 100, "hits": 77}}
    assert extras.pick_interval({"market": "Match winner"}, rep)[0] < 0.78
    assert extras.pick_interval({"market": "Double chance"}, rep)
    assert extras.pick_interval({"market": "Corners"}, rep) is None
