"""Wiring tests for §15 autolearn: fast-update routes, signals/context
status, live-event recording, CLV/context endpoints, and the ensemble /
100-Check autolearn blocks. No network, no disk, no Render calls.
"""

import pytest
from fastapi.testclient import TestClient

from app import context_learn, fastupdate
from app.main import create_app


@pytest.fixture
def client(monkeypatch):
    # In-memory stores so routes never touch disk or Postgres.
    fu_store, cl_store = {}, {}

    def fu_read(name, default):
        return fu_store.get(name, default)

    def fu_write(name, value):
        fu_store[name] = value

    monkeypatch.setattr(fastupdate.storage, "read", fu_read)
    monkeypatch.setattr(fastupdate.storage, "write", fu_write)
    monkeypatch.setattr(context_learn, "_read", lambda n, d: cl_store.get(n, d))
    monkeypatch.setattr(context_learn, "_write", lambda n, v: cl_store.__setitem__(n, v))
    fastupdate._events_cache = None
    fastupdate._warmup_cache = None
    return TestClient(create_app(load_data=False, access_key=""))


def test_updates_route_empty_and_after_event(client):
    assert client.get("/api/updates?since=0").json()["events"] == []
    fastupdate.record_event("goal", "f1", {"home": "A", "away": "B"})
    out = client.get("/api/updates?since=0").json()
    assert out["latest_seq"] >= 1
    assert out["summary"]["scores_changed"] == 1
    assert out["summary"]["fixtures"] == ["f1"]
    assert client.get(f"/api/updates?since={out['latest_seq']}").json()["events"] == []


def test_keepalive_route(client):
    out = client.get("/api/keepalive").json()
    assert out["guidance"]
    assert "Render" in out["guidance"]


def test_autolearn_status_route(client):
    out = client.get("/api/autolearn").json()
    assert set(out) >= {"fastupdate", "signals", "context", "clv", "warmup", "note"}
    assert out["context"]["coverage"]["womens_football"].startswith("not carried")
    assert out["signals"]["xg"]["known"] is True


def test_status_carries_autolearn_block(client):
    out = client.get("/api/status").json()
    assert "autolearn" in out
    assert "fastupdate" in out["autolearn"]
    assert "context" in out["autolearn"]


def test_live_event_red_card_not_repriced(client):
    out = client.post("/api/live/event", json={"kind": "red_card", "fixture_id": "f1",
                                               "home": "A", "away": "B"}).json()
    assert out["repriced"] is False
    assert "not carried" in out["note"]
    assert client.post("/api/live/event", json={"kind": "rain"}).status_code == 400


def test_live_event_goal_points_to_reprice(client):
    out = client.post("/api/live/event", json={"kind": "goal", "fixture_id": "f1"}).json()
    assert out["repriced"] is False
    assert "reprice" in out["note"]


def test_clv_record_and_summary(client):
    assert client.get("/api/autolearn/clv").json()["n"] == 0
    out = client.post("/api/autolearn/clv", json={"fixture_id": "f1", "market": "1X2",
                                                  "selection": "home", "model_price": 2.2,
                                                  "closing_price": 2.0}).json()
    assert out["recorded"] is True
    assert out["row"]["beat_close"] is True
    summary = client.get("/api/autolearn/clv").json()
    assert summary["n"] == 1 and summary["beat_close_pct"] == 100.0


def test_context_event_recorded(client):
    out = client.post("/api/autolearn/context-event",
                      json={"kind": "manager_change", "team": "Arsenal",
                            "detail": "New manager appointed", "date": "2026-12-10"}).json()
    assert out["recorded"] is True
    assert out["event"]["kind"] == "manager_change"
    assert client.get("/api/autolearn").json()["context"]["manager_events"] == 1
    assert client.post("/api/autolearn/context-event",
                       json={"kind": "mystery", "team": "X"}).json().get("recorded") is False


def test_warmup_status_never_warmed(client):
    assert client.get("/api/autolearn").json()["warmup"]["warmed"] is False
