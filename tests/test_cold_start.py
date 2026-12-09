"""Cold-start behaviour: stale snapshots must never show a dead error.

Regression for the live fault on 9 Dec 2026, after the Football fix
(commit 4bebb9d) was deployed to Render: the Football tab STILL showed
"Couldn't load fixtures — football-data.co.uk did not return enough
results" even though that string no longer exists in the live code path.

Root cause, two layers:

1. The app restores its API snapshot from Postgres BEFORE hub.load()
   finishes, and /healthz still says loaded:false minutes after a deploy
   (a cold start loads 9 sports sequentially; Football alone spent ~80s
   on doomed 3x3 retries against the unreachable football-data.co.uk).
   While not loaded, the snapshot middleware serves the PREVIOUS run's
   /api/sports response — football available:false with the old fatal
   error — and the frontend shows sport.error verbatim. "Try again" and
   reload just re-serve the same stale snapshot.

2. The doomed retries themselves: each .co.uk season zip cost ~12s of
   retries (cached_bytes 3 attempts x http_get 3 attempts with sleeps).

Fixes tested here: the middleware rewrites a stale dead-sport error to
an honest "updating" message (serve-time only, stored snapshot
untouched), and the .co.uk downloads fail fast with one short attempt.
"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from app import snapshot
from app.main import STALE_SPORT_MESSAGE, create_app
from app.sports.football import Football

OLD_ERROR = "football-data.co.uk did not return enough results"

STALE_SPORTS = [
    {"id": "football", "name": "Football", "available": False, "error": OLD_ERROR,
     "competitions": [], "data_through": None},
    {"id": "basketball", "name": "Basketball", "available": True, "error": None,
     "competitions": [], "data_through": "2026-12-09"},
]


def _client_with_stale(monkeypatch, tmp_path, key, body):
    monkeypatch.setattr("app.config.settings.cache_dir", tmp_path)
    app = create_app(load_data=False, access_key="")
    client = TestClient(app)
    with client:
        app.state.hub.loaded = False
        snapshot.put(key, body)
        yield client, app
        snapshot._data.pop(key, None)


def test_stale_sports_list_rewrites_dead_error(monkeypatch, tmp_path):
    """Stale /api/sports: football's old fatal error becomes 'updating'."""
    for client, app in _client_with_stale(
        monkeypatch, tmp_path, "/api/sports", STALE_SPORTS
    ):
        response = client.get("/api/sports")
        assert response.status_code == 200
        assert response.headers.get("X-RDK-Stale") == "1"
        rows = response.json()
        football = next(row for row in rows if row["id"] == "football")
        assert football["available"] is False
        assert OLD_ERROR not in response.text
        assert football["error"] == STALE_SPORT_MESSAGE
        basketball = next(row for row in rows if row["id"] == "basketball")
        assert basketball["available"] is True and basketball["error"] is None
        # The stored snapshot itself is untouched by the serve-time rewrite.
        stored = snapshot.get("/api/sports")
        assert stored is not None and OLD_ERROR in stored[1]


def test_stale_single_sport_rewrites_dead_error(monkeypatch, tmp_path):
    """Stale /api/sports/football: same rewrite for the single-sport body."""
    body = dict(STALE_SPORTS[0])
    for client, app in _client_with_stale(
        monkeypatch, tmp_path, "/api/sports/football", body
    ):
        response = client.get("/api/sports/football")
        assert response.status_code == 200
        assert response.headers.get("X-RDK-Stale") == "1"
        assert OLD_ERROR not in response.text
        assert response.json()["error"] == STALE_SPORT_MESSAGE


def test_stale_healthy_sports_pass_through_unchanged(monkeypatch, tmp_path):
    """A stale snapshot with no dead sport is served byte-for-byte."""
    healthy = [dict(row, available=True, error=None) for row in STALE_SPORTS]
    for client, app in _client_with_stale(
        monkeypatch, tmp_path, "/api/sports", healthy
    ):
        response = client.get("/api/sports")
        assert response.status_code == 200
        assert response.json() == healthy


def test_cached_bytes_attempts_bounds_retries(monkeypatch, tmp_path):
    """attempts=1 means exactly one HTTP attempt, however it fails."""
    from app import store

    calls = []
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    def failing_http_get(url, timeout=45.0, user_agent=None, attempts=3):
        calls.append((url, attempts))
        raise ConnectionError("Network is unreachable")

    monkeypatch.setattr(store, "http_get", failing_http_get)
    path = tmp_path / "season.zip"
    with pytest.raises(ConnectionError):
        store.cached_bytes("https://example.invalid/x.zip", path,
                           max_age_hours=1, timeout=10, attempts=1)
    assert len(calls) == 1 and calls[0][1] == 1


def test_football_history_downloads_fail_fast(monkeypatch):
    """The .co.uk season zips and fixtures.csv get one short attempt each."""
    from app.sports import football as football_mod

    calls = []

    def failing_cached_bytes(url, path, **kwargs):
        calls.append((url, kwargs))
        raise ConnectionError("Network is unreachable")

    monkeypatch.setattr(football_mod, "cached_bytes", failing_cached_bytes)
    sport = Football()
    assert sport._matches_from_football_data_co_uk() == []
    assert len(calls) == 6  # one per season, no retries
    assert all(kwargs.get("attempts") == 1 and kwargs.get("timeout") == 10
               for _, kwargs in calls)
    assert sport._fixture_odds() == {}
    assert len(calls) == 7
    assert calls[-1][1].get("attempts") == 1


def test_football_data_org_skips_final_pacing_sleep(monkeypatch, tmp_path):
    """8 competitions, 7 pacing sleeps — none after the last one."""
    from app.integrations import football_data_org as fdorg

    monkeypatch.setattr("app.config.settings.cache_dir", tmp_path)
    monkeypatch.setattr(fdorg, "enabled", lambda: True)
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda seconds: sleeps.append(seconds))

    def fake_get(path, params=None):
        return {"matches": [{
            "utcDate": "2026-12-06T15:00:00Z",
            "homeTeam": {"name": "Arsenal"},
            "awayTeam": {"name": "Chelsea"},
            "score": {"fullTime": {"home": 2, "away": 1}},
        }]}

    monkeypatch.setattr(fdorg, "_get", fake_get)
    matches = fdorg.fetch_history_matches()
    assert len(matches) == 8
    assert sleeps == [6.0] * 7
