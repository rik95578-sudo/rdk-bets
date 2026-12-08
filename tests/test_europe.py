"""Champions League ratings: ClubElo names, the goal conversion, and the Dixon-Coles fallback."""

from datetime import date

from app.data.clubelo import ClubElo, EloClub, elo_on, elo_to_lambdas, parse_history_html, parse_ranking_html, parse_ratings_csv
from app.models.goals import GoalModel
from app.naming import norm
from app.sports.common import Fixture
from app.sports.football import Football

RANKING = """
href="/ManCity">Man City<span class="min481"></span></a></td>', '1996', '+0.1', '2.1'],
href="/Sporting">Sporting<span class="x"></span></a></td>', '1854', '+0.1', '1.4'],
href="/SportingB">Sporting B<span class="x"></span></a></td>', '1400', '+0.1', '1.0'],
href="/Inter">Internazionale<span class="x"></span></a></td>', '1950', '+0.1', '1.8'],
href="/intermiami">Inter Miami<span class="x"></span></a></td>', '1600', '+0.1', '1.2'],
href="/Viking">Viking<span class="x"></span></a></td>', '1709', '+0.1', '1.3'],
href="/Galatasaray">Galatasaray<span class="x"></span></a></td>', '1831', '+0.1', '1.6'],
href="/AZ">AZ<span class="x"></span></a></td>', '1687', '+0.1', '1.5'],
href="/Brugge">Brugge<span class="x"></span></a></td>', '1812', '+0.1', '1.7'],
href="/Shakhtar">Shakhtar<span class="x"></span></a></td>', '1667', '+0.1', '1.4'],
href="/SpartaPraha">Sparta Praha<span class="x"></span></a></td>', '1631', '+0.1', '1.3'],
href="/SlovanBratislava">Slovan<span class="x"></span></a></td>', '1540', '+0.1', '1.2'],
href="/SlovanLiberec">Slovan Liberec<span class="x"></span></a></td>', '1556', '+0.1', '1.2'],
href="/FCKobenhavn">FC Kobenhavn<span class="x"></span></a></td>', '1670', '+0.1', '1.4'],
href="/az-picerno">AZ Picerno<span class="x"></span></a></td>', '1436', '+0.1', '1.0'],
""" + "\n".join(
    f'href="/Club{i}">Club {i}<span class="x"></span></a></td>\', \'1500\', \'+0\', \'1\','
    for i in range(60)
)

CSV = "Rank,Club,Country,Level,Elo,From,To\n" + "\n".join(
    f"{i},Club {i},ENG,1,{1500 + i},2026-12-01,2026-12-08" for i in range(60)
)

HISTORY = """
var vegaJson = {"datasets": {"data-1": [
  {"Date": "2024-09-01T00:00:00", "Elo": 1800.0, "Golo": 1.0, "segment_id": 0},
  {"Date": "2024-10-01T00:00:00", "Elo": 1820.0, "Golo": 1.0, "segment_id": 0}
]}};
"""


def _elo() -> ClubElo:
    table = ClubElo()
    table.clubs = parse_ranking_html(RANKING.encode())
    table.by_norm = {norm(club.name): club for club in table.clubs}
    table.available = True
    return table


def test_equal_clubs_keep_the_preset_home_split_and_a_gap_moves_the_rates():
    home, away = elo_to_lambdas(1900, 1900)
    assert abs(home - 1.45) < 1e-9
    assert abs(away - 1.15) < 1e-9
    strong, weak = elo_to_lambdas(2000, 1700)
    assert strong > home > away > weak
    assert strong + weak > 1.5


def test_ranking_and_csv_parsers_and_history_use_the_rating_from_before_the_match():
    clubs = parse_ranking_html(RANKING.encode())
    assert clubs[0] == EloClub("ManCity", "Man City", 1996)
    assert len(parse_ratings_csv(CSV.encode())) == 60
    history = parse_history_html(HISTORY.encode())
    assert elo_on(history, date(2024, 9, 15)) == 1800
    assert elo_on(history, date(2024, 10, 1)) == 1800
    assert elo_on(history, date(2024, 8, 1)) is None


def test_espn_names_do_not_land_on_the_wrong_club():
    table = _elo()
    assert table.match("Manchester City").slug == "ManCity"
    assert table.match("Sporting CP").slug == "Sporting"
    assert table.match("Inter Milan").slug == "Inter"
    assert table.match("AZ Alkmaar").name == "AZ"
    assert table.match("Club Brugge").name == "Brugge"
    assert table.match("Shakhtar Donetsk").name == "Shakhtar"
    assert table.match("Sparta Prague").name == "Sparta Praha"
    assert table.match("Slovan Bratislava").name == "Slovan"
    assert table.match("F.C. København").name == "FC Kobenhavn"
    assert table.match("Inter") is None


def test_same_league_tie_uses_dixon_coles_and_a_cross_league_tie_uses_clubelo():
    football = Football()
    football.available = True
    football.models = {
        "E0": GoalModel(
            attack={"Arsenal": 0.2, "Chelsea": 0.0},
            defense={"Arsenal": -0.05, "Chelsea": 0.05},
            mu=0.15,
            home_adv=0.2,
            rho=-0.1,
            method="dixon-coles-test",
            n_matches=200,
        )
    }
    football.index.add("Arsenal", competition_id="E0", competition_name="Premier League")
    football.index.add("Chelsea", competition_id="E0", competition_name="Premier League")
    football.clubelo = _elo()
    domestic = football._european_fixture(
        Fixture(
            id="fb_UCL_arsenal_chelsea",
            sport="football",
            competition_id="UCL",
            competition_name="Champions League",
            start_time="2026-12-09T20:00Z",
            home="Arsenal",
            away="Chelsea",
            badge="UCL",
        )
    )
    assert domestic["model"] == "dixon-coles-test"
    assert domestic["competition_id"] == "UCL"
    assert domestic["competition_name"] == "Champions League"
    assert abs(sum(item["probability"] for item in domestic["outcomes"]) - 1) < 1e-6
    european = football._european_fixture(
        Fixture(
            id="fb_UCL_viking_galatasaray",
            sport="football",
            competition_id="UCL",
            competition_name="Champions League",
            start_time="2026-12-09T20:00Z",
            home="Viking FK",
            away="Galatasaray",
            badge="UCL",
        )
    )
    assert european["model"].startswith("ClubElo")
    assert european["competition_id"] == "UCL"
    assert {item["key"] for item in european["markets"]} == {"ou25", "ou35", "btts"}
    assert european["most_likely_scores"]
    assert european["score_matrix"]["probabilities"]
    assert european["ratings"]["away"]["elo"] == 1831
    names = [row["name"] for row in football.competitions()]
    assert names[:3] == ["Champions League", "Europa League", "Conference League"]
    assert football.competitions()[0]["badge"] == "UCL"
