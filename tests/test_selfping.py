"""§19 self-ping: the app pings its own /healthz every 60 seconds while it
runs, records the result in the self-heal log + /api/status, and says
honestly that a self-ping cannot wake the app from Render's free-tier
sleep. No network to Render, no disk, no real ping in tests."""

import pytest
from fastapi.testclient import TestClient

from app import fastupdate, selfheal
from app.main import _self_ping, create_app


@pytest.fixture
def mem(monkeypatch):
    store = {}

    def read(name, default):
        return store.get(name, default)

    def write(name, value):
        store[name] = value

    monkeypatch.setattr(selfheal, "_read", read)
    monkeypatch.setattr(selfheal, "_write", write)
    return store


def test_cadence_is_60_seconds():
    assert selfheal.SELF_PING_CADENCE_SECONDS == 60


def test_should_self_ping_due_when_never_and_after_60s(mem):
    assert selfheal.should_self_ping(None) is True
    assert selfheal.should_self_ping("2026-12-10T10:00:00+00:00",
                                     "2026-12-10T10:01:00+00:00") is True
    assert selfheal.should_self_ping("2026-12-10T10:00:00+00:00",
                                     "2026-12-10T10:00:30+00:00") is False
    assert selfheal.should_self_ping("not-a-date") is True


def test_record_self_ping_in_status_and_health_log(mem):
    entry = selfheal.record_self_ping("ok", "/healthz answered 200.")
    assert entry["kind"] == "self_ping"
    status = selfheal.status()
    assert status["last_self_ping_at"] == entry["at"]
    assert status["last_self_ping"]["status"] == "ok"
    assert status["self_ping_cadence_seconds"] == 60
    assert "cannot wake" in status["self_ping_note"]
    log = selfheal.health_log()
    assert log and log[0]["kind"] == "self_ping" and log[0]["status"] == "ok"


def test_record_self_ping_never_raises(mem, monkeypatch):
    monkeypatch.setattr(selfheal, "_write", lambda n, v: (_ for _ in ()).throw(RuntimeError("disk gone")))
    # Must not raise even when storage is broken.
    out = selfheal.record_self_ping("ok", "x")
    assert out["status"] == "ok"


def test_self_ping_ok_records_ok(monkeypatch, mem):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://rdk-bets.onrender.com")

    class Resp:
        status_code = 200

    monkeypatch.setattr("httpx.get", lambda url, timeout: Resp())
    result = _self_ping()
    assert result["status"] == "ok"
    assert selfheal.status()["last_self_ping"]["status"] == "ok"


def test_self_ping_failure_records_failed_and_never_raises(monkeypatch, mem):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://rdk-bets.onrender.com")

    def boom(url, timeout):
        raise ConnectionError("down")

    monkeypatch.setattr("httpx.get", boom)
    result = _self_ping()  # must not raise
    assert result["status"] == "failed"
    assert selfheal.status()["last_self_ping"]["status"] == "failed"


def test_self_ping_skipped_without_public_url(monkeypatch, mem):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    result = _self_ping()
    assert result["status"] == "skipped"
    assert selfheal.status()["last_self_ping"]["status"] == "skipped"


def test_keepalive_guidance_states_sleep_limitation_honestly():
    out = fastupdate.keepalive_status(None)
    guidance = out["guidance"]
    assert "Render" in guidance and "free tier" in guidance
    assert "240" in guidance
    assert "cannot wake" in guidance
    assert "spun it down" in guidance or "spun down" in guidance
    assert "outside 1-minute ping" in guidance
    assert "self-ping is the in-app backup" in guidance


def test_status_route_carries_last_self_ping(monkeypatch, mem):
    selfheal.record_self_ping("ok", "/healthz answered 200.")
    client = TestClient(create_app(load_data=False, access_key=""))
    block = client.get("/api/status").json()["selfheal"]
    assert block["last_self_ping_at"] is not None
    assert block["last_self_ping"]["status"] == "ok"
    assert block["self_ping_cadence_seconds"] == 60
