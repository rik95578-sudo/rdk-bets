"""Football fixtures must survive football-data.co.uk being unreachable.

Regression for the live fault on 9 Dec 2026: the Football tab showed
"Couldn't load fixtures — football-data.co.uk did not return enough
results" because Football._load raised when the .co.uk zip files returned
under 100 matches, which killed the whole sport before the (working) ESPN
fixtures were even read. The fix: history falls back to football-data.org,
and fixtures load from ESPN even with no history at all, with predictions
from ClubElo in that degraded case.
"""

from datetime import date, timedelta

import pytest

from app.data.clubelo import EloClub
from app.integrations import football_data_org
from app.sports.football import Football

TODAY = date.today()
START = f"{TODAY.isoformat()}T15:00:00Z"

_TEAMS = [
    "Arsenal", "Liverpool", "Chelsea", "Man City", "Tottenham",
    "Newcastle", "Brighton", "West Ham", "Aston Villa", "Everton",
    "Leeds", "Wolves", "Brentford", "Fulham", "Crystal Palace",
    "Nottm Forest", "Bournemouth", "Sunderland", "Burnley", "Leicester",
]


def _espn_payload():
    def event(home, away):
        return {
            "date": START,
            "competitions": [{
                "date": START,
                "status": {"type": {"state": "pre"}},
                "competitors": [
                    {"homeAway": "home", "team": {"displayName": home}},
                    {"homeAway": "away", "team": {"displayName": away}},
                ],
            }],
        }

    return {
        "leagues": [{"calendar": []}],
        "events": [event("Arsenal", "Liverpool"), event("Chelsea", "Man City")],
    }


def _synthetic_history():
    """190 finished E0 matches: every pair of 20 teams once, Sep–Dec 2026."""
    rows = []
    day = date(2026, 9, 1)
    for i, home in enumerate(_TEAMS):
        for j, away in enumerate(_TEAMS):
            if i >= j:
                continue
            rows.append({
                "date": day, "competition": "E0", "home": home, "away": away,
                "hg": 2 if (i + j) % 3 else 1, "ag": 1 if (i + j) % 2 else 0,
                "odds": None, "season": "",
            })
            day += timedelta(days=1)
            if day > date(2026, 12, 8):
                day = date(2026, 9, 1)
    return rows


def _patch_network(monkeypatch, tmp_path):
    """Point the on-disk cache at tmp, and make the .co.uk zips fail."""
    monkeypatch.setattr("app.config.settings.cache_dir", tmp_path)
    monkeypatch.setattr(
        "app.sports.football.cached_bytes",
        lambda *a, **k: (_ for _ in ()).throw(ConnectionError("Network is unreachable")),
    )
    monkeypatch.setattr("app.sports.football.scoreboard", lambda *a, **k: _espn_payload())


class _EloStub:
    available = True
    error = None

    def load(self):
        return None

    def match(self, name):
        ratings = {"Arsenal": 1900, "Liverpool": 1850, "Chelsea": 1800, "Man City": 1950}
        return EloClub(slug=name.replace(" ", ""), name=name, elo=ratings.get(name, 1700))


class _NoElo:
    available = False
    error = "unavailable"

    def load(self):
        return None

    def match(self, name):
        return None


def _football(monkeypatch, tmp_path, elo):
    _patch_network(monkeypatch, tmp_path)
    football = Football()
    football.clubelo = elo
    return football


def test_football_data_org_fallback_fits_a_league(monkeypatch, tmp_path):
    football = _football(monkeypatch, tmp_path, _NoElo())
    monkeypatch.setattr(
        "app.integrations.football_data_org.fetch_history_matches",
        lambda season=None: _synthetic_history(),
    )
    football.load()
    assert football.available is True
    assert football.error is None
    assert football.degraded is False
    assert "football-data.org" in football.history_source
    assert "E0" in football.models
    assert football.describe()["available"] is True
    fixtures = football.fixtures_public(None, 16)
    assert len(fixtures) >= 2
    assert {row["home"] for row in fixtures} >= {"Arsenal", "Chelsea"}
    assert ("Arsenal", "Liverpool") in {(r["home"], r["away"]) for r in fixtures}
    pred = football.predict(fixture_id=fixtures[0]["id"])
    assert "dixon-coles" in pred["model"] or "maher" in pred["model"]
    assert abs(sum(item["probability"] for item in pred["outcomes"]) - 1) < 1e-6


def test_no_history_at_all_still_loads_fixtures_via_espn_and_clubelo(monkeypatch, tmp_path):
    football = _football(monkeypatch, tmp_path, _EloStub())
    monkeypatch.setattr(
        "app.integrations.football_data_org.fetch_history_matches",
        lambda season=None: [],
    )
    football.load()
    assert football.available is True
    assert football.error is None
    assert football.degraded is True
    assert football.history_source == "none"
    assert football.models == {}
    assert football.describe()["available"] is True
    assert "ClubElo" in football.describe()["model"]
    fixtures = football.fixtures_public(None, 16)
    assert len(fixtures) >= 2
    pred = football.predict(fixture_id=fixtures[0]["id"])
    assert pred["model"].startswith("ClubElo")
    assert abs(sum(item["probability"] for item in pred["outcomes"]) - 1) < 1e-6
    assert "did not return enough results" not in (football.error or "")


def test_nothing_at_all_is_an_honest_unavailable_not_the_old_message(monkeypatch, tmp_path):
    football = _football(monkeypatch, tmp_path, _NoElo())
    monkeypatch.setattr(
        "app.integrations.football_data_org.fetch_history_matches",
        lambda season=None: [],
    )
    monkeypatch.setattr("app.sports.football.scoreboard", lambda *a, **k: None)
    football.load()
    assert football.available is False
    assert football.error is not None
    assert "did not return enough results" not in football.error
    assert "fixtures unavailable" in football.error


def test_fdorg_parser_and_history_fetch(monkeypatch):
    raw = {
        "utcDate": "2026-12-06T17:30:00Z",
        "homeTeam": {"name": "Manchester City FC"},
        "awayTeam": {"name": "Arsenal FC"},
        "score": {"fullTime": {"home": 2, "away": 1}},
    }
    parsed = football_data_org.parse_fdorg_match(raw, "E0")
    assert parsed == {
        "date": date(2026, 12, 6), "competition": "E0",
        "home": "Manchester City FC", "away": "Arsenal FC",
        "hg": 2, "ag": 1, "odds": None, "season": "",
    }
    assert football_data_org.parse_fdorg_match(
        {**raw, "score": {"fullTime": {"home": None, "away": None}}}, "E0") is None
    assert isinstance(football_data_org.current_season(), int)

    store = {}
    monkeypatch.setattr(
        football_data_org.storage, "read", lambda name, default: store.get(name, default))
    monkeypatch.setattr(
        football_data_org.storage, "write", lambda name, value: store.__setitem__(name, value))
    calls = []
    monkeypatch.setattr(
        football_data_org, "_get",
        lambda path, params=None: calls.append(path) or {"matches": [raw]},
    )
    monkeypatch.setattr(football_data_org.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("FOOTBALL_DATA_ORG_KEY", "test-key")
    matches = football_data_org.fetch_history_matches(season=2026)
    assert len(calls) == len(football_data_org.FDORG_LEAGUE_CODES)
    assert len(matches) == len(football_data_org.FDORG_LEAGUE_CODES)
    assert {m["competition"] for m in matches} <= set(football_data_org.FDORG_LEAGUE_CODES.values())
    # Second call is served from cache: no more API calls.
    assert len(football_data_org.fetch_history_matches(season=2026)) == len(matches)
    assert len(calls) == len(football_data_org.FDORG_LEAGUE_CODES)
