"""Core model tests. These do not touch the network."""

from datetime import date, timedelta

import numpy as np
import pytest

from app.models.elo import EloTable, win_probability
from app.models.goals import (
    blend_market,
    both_teams_score,
    expected_goals,
    fit_goals,
    goal_matrix,
    outcome_probs,
    over_under,
    time_weights,
)
from app.models.metrics import accuracy, brier, devig, log_loss
from app.models.records import FighterRecord, parse_infobox, predict_bout
from app.naming import NameIndex


def test_time_weights_prefer_recent_matches():
    start = date(2024, 1, 1)
    dates = [start + timedelta(days=30 * i) for i in range(6)]
    weights = time_weights(dates, half_life_days=140)
    assert weights[-1] == pytest.approx(1.0)
    assert weights[0] < weights[-1]
    assert list(weights) == sorted(weights)


def test_matrix_is_a_distribution_and_rho_lifts_the_draw():
    base = goal_matrix(1.35, 1.05, 0.0)
    adjusted = goal_matrix(1.35, 1.05, -0.1)
    assert base.shape == (11, 11)
    assert float(base.sum()) == pytest.approx(1.0)
    assert float(adjusted.sum()) == pytest.approx(1.0)
    assert np.isfinite(adjusted).all()
    assert adjusted.min() >= 0
    # A negative rho is the usual Dixon-Coles sign: 0-0 and 1-1 become more likely.
    assert adjusted[0, 0] > base[0, 0]
    assert adjusted[1, 1] > base[1, 1]
    home, draw, away = outcome_probs(adjusted)
    assert home + draw + away == pytest.approx(1.0)
    over, under = over_under(adjusted, 2.5)
    assert over + under == pytest.approx(1.0)
    yes, no = both_teams_score(adjusted)
    assert yes + no == pytest.approx(1.0, abs=1e-9)
    gh, ga = expected_goals(adjusted)
    assert 1.0 < gh < 1.8
    assert 0.7 < ga < 1.5


def test_market_blend_moves_toward_the_book_and_stays_normalised():
    mat = goal_matrix(1.8, 0.8, -0.05)
    blended = blend_market(mat, (0.40, 0.30, 0.30), weight=0.5)
    assert float(blended.sum()) == pytest.approx(1.0)
    model = outcome_probs(mat)
    mixed = outcome_probs(blended)
    assert mixed[0] < model[0]
    assert abs(sum(mixed) - 1) < 1e-9


def test_fit_recovers_attacking_order():
    rng = np.random.default_rng(7)
    teams = [f"T{i}" for i in range(8)]
    true_att = {team: (i - 3.5) * 0.22 for i, team in enumerate(teams)}
    true_def = {team: (3.5 - i) * 0.12 for i, team in enumerate(teams)}
    rows = []
    day = date(2023, 8, 1)
    for _round in range(4):
        for i, home in enumerate(teams):
            for away in teams[i + 1 :]:
                for swap in (False, True):
                    h, a = (away, home) if swap else (home, away)
                    lam_h = np.exp(0.15 + 0.22 + true_att[h] + true_def[a])
                    lam_a = np.exp(0.15 + true_att[a] + true_def[h])
                    rows.append((day, h, a, int(rng.poisson(lam_h)), int(rng.poisson(lam_a))))
                    day += timedelta(days=1)
    model = fit_goals(rows, joint_mle=True, min_team_matches=4)
    order = [model.attack[team] for team in teams]
    assert order == sorted(order)
    home, draw, away = outcome_probs(goal_matrix(*model.lambdas("T7", "T0"), model.rho))
    assert home > away
    assert model.n_matches > 100


def test_elo_favourite_and_update_direction():
    assert win_probability(1600, 1500) > 0.6
    table = EloTable(k=24, home_adv=60)
    before = table.get("Home")
    table.update("Home", "Away", 2, 0)
    assert table.get("Home") > before
    assert table.expect("Home", "Away") > 0.5
    assert "W" in table.form("Home")


def test_log_loss_and_brier_against_a_known_case():
    rows = np.array([[0.6, 0.3, 0.1], [0.2, 0.2, 0.6]])
    outcomes = np.array([0, 2])
    assert log_loss(rows, outcomes) == pytest.approx(-(np.log(0.6) + np.log(0.6)) / 2)
    assert accuracy(rows, outcomes) == 1.0
    # (0.4^2+0.3^2+0.1^2)=0.26 and (0.2^2+0.2^2+0.4^2)=0.24, averaged.
    assert brier(rows, outcomes) == pytest.approx(0.25)
    assert sum(devig([2.0, 3.5, 3.6])) == pytest.approx(1.0)


def test_boxing_record_parser_and_favourite():
    text = """
{{Infobox boxer
| name = Oleksandr Usyk
| total = 25
| wins = 25
| KO = 16
| stance = [[Southpaw stance|Southpaw]]
| weight = [[Heavyweight]]
| birth_date = {{birth date and age|df=y|1987|1|17}}
| reach = 78 in
}}
"""
    other = """
{{Infobox boxer
| name = Prospect
| wins = 8
| losses = 6
| draws = 0
| KO = 2
| weight = [[Cruiserweight (boxing)|Cruiserweight]]
| birth_date = {{birth date and age|1998|5|2}}
}}
"""
    usyk = parse_infobox(text, fallback_name="Usyk", today=date(2026, 12, 8))
    prospect = parse_infobox(other, fallback_name="Prospect", today=date(2026, 12, 8))
    assert usyk is not None and usyk.losses == 0 and usyk.kos == 16
    assert usyk.age == pytest.approx(39.9, abs=0.2)
    assert usyk.stance.startswith("Southpaw")
    bout = predict_bout(usyk, prospect, sport="boxing")
    assert bout["p_a"] > bout["p_b"]
    assert bout["confidence"] <= 0.42
    assert abs(bout["p_a"] + bout["p_b"] + bout["p_draw"] - 1) < 1e-9
    assert any("Weight" in w for w in bout["warnings"])
    methods = bout["methods"]
    assert sum(methods.values()) == pytest.approx(1.0, abs=1e-6)


def test_missing_loss_line_is_inferred_from_the_total():
    text = "{{Infobox boxer\n| name = Ace\n| total = 10\n| wins = 10\n| KO = 7\n}}"
    rec = parse_infobox(text, fallback_name="Ace")
    assert rec is not None
    assert rec.losses == 0 and rec.wins == 10


def test_name_resolution_aliases_and_ambiguity():
    index = NameIndex(
        {
            "manchester city": "man city",
            "nottingham forest": "nottm forest",
            "paris saint germain": "paris sg",
            "paris fc": "paris",
            "psg": "paris sg",
        }
    )
    index.add("Man City", competition_id="E0", competition_name="Premier League")
    index.add("Man United", competition_id="E0", competition_name="Premier League")
    index.add("Nott'm Forest", competition_id="E0", competition_name="Premier League")
    index.add("Paris SG", competition_id="F1", competition_name="Ligue 1")
    index.add("Paris FC", competition_id="F1", competition_name="Ligue 1")
    assert index.resolve("Manchester City").name == "Man City"
    assert index.resolve("Nottingham Forest").name == "Nott'm Forest"
    assert index.resolve("PSG").name == "Paris SG"
    from app.errors import PredictError

    with pytest.raises(PredictError) as caught:
        index.resolve("Paris")
    assert caught.value.status == 409
    with pytest.raises(PredictError):
        index.resolve("Man")
