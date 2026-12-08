"""Instant-on snapshot, keep-alive endpoint, live scores and storage fallback."""

from fastapi.testclient import TestClient

from app import godmode, live, snapshot, storage
from app.main import create_app


def test_snapshot_served_while_loading_and_recorded_when_loaded(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(load_data=False, access_key="")
    hub = app.state.hub
    with TestClient(app) as client:
        hub.loaded = False
        snapshot.put("/api/sports", [{"id": "cached"}])
        r = client.get("/api/sports")
        assert r.status_code == 200 and r.headers.get("X-RDK-Stale") == "1"
        assert r.json() == [{"id": "cached"}]
        hub.loaded = True
        r = client.get("/api/sports")
        assert r.status_code == 200 and "X-RDK-Stale" not in r.headers
        assert snapshot.get("/api/sports")[1] == r.text


def test_key_strips_access_key_and_sorts():
    assert snapshot.key_for("/api/godmode", "threshold=0.7&days=7&key=secret") == "/api/godmode?days=7&threshold=0.7"
    assert not snapshot.cacheable("/api/live") and snapshot.cacheable("/api/tracker")


def test_snapshot_save_and_load_roundtrip(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(storage.settings, "cache_dir", tmp_path)
    snapshot.put("/api/x", {"a": 1})
    assert snapshot.save(force=True)
    snapshot._data.clear()
    assert snapshot.load() >= 1 and snapshot.get("/api/x")[1] == '{"a": 1}'


def test_healthz_is_public_with_gate():
    app = create_app(load_data=False, access_key="not-the-real-one")
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/sports").status_code == 401
        assert client.get("/api/live").status_code == 401


def test_godmode_restores_saved_candidates(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(storage.settings, "cache_dir", tmp_path)
    storage.write("godmode_candidates.json", {"at": 1.0, "candidates": [
        {"start_time": "2099-01-01T15:00:00", "probability": 0.8, "key": "home", "market": "Match winner"}]})
    godmode._cache.update(at=0.0, candidates=[])
    assert godmode.load_cached() == 1
    assert godmode._cache["candidates"] and godmode._cache.get("restored_at") == 1.0

    class EmptyHub:
        loaded = False

        def snapshot(self):
            return {}
    assert godmode._build(EmptyHub(), 7)  # keeps the restored list
    godmode._cache.update(at=0.0, candidates=[])
    godmode._cache.pop("restored_at", None)


def test_live_event_parsing():
    ev = {"id": "1", "uid": "s:600~l:700~e:1", "date": "2026-12-08T17:00Z", "competitions": [{
        "status": {"displayClock": "63'", "type": {"state": "in", "shortDetail": "63'"}},
        "competitors": [
            {"homeAway": "home", "score": "2", "team": {"displayName": "Barcelona", "shortDisplayName": "Barcelona"}},
            {"homeAway": "away", "score": "0", "team": {"displayName": "Espanyol", "shortDisplayName": "Espanyol"}}]}]}
    row = live._event("football", ev)
    assert row["score_home"] == "2" and row["state"] == "in" and row["league"] == "700"
    ev["competitions"][0]["status"]["type"]["state"] = "pre"
    assert live._event("football", ev) is None


def test_prewarm_puts_fixture_lists(monkeypatch):
    from app.main import _prewarm_snapshot

    class Sport:
        def describe(self):
            return {"id": "football", "competitions": [{"id": "E0"}, {"id": "SP1"}]}

        def fixtures_public(self, comp, days):
            return [{"id": f"{comp}-1"}]

    class H:
        def snapshot(self):
            return {"football": Sport()}
    _prewarm_snapshot(H())
    assert snapshot.get("/api/sports/football/fixtures?competition=E0&days=16")[1] == '[{"id": "E0-1"}]'
    assert snapshot.get("/api/sports/football")
