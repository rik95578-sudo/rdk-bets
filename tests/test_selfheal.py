"""Tests for app.selfheal: auto bug-fix + auto-update + emergency manual
controls. Pure functions + storage-backed state faked in-memory, plus
route tests through create_app(load_data=False, access_key="").
No network, no disk, no Render calls.
"""

import pytest
from fastapi.testclient import TestClient

from app import selfheal, snapshot
from app.main import create_app

OLD_ERROR = "football-data.co.uk did not return enough results"


@pytest.fixture
def fake_store(monkeypatch):
    store = {}

    def read(name, default):
        return store.get(name, default)

    def write(name, value):
        store[name] = value

    monkeypatch.setattr(selfheal, "_read", read)
    monkeypatch.setattr(selfheal, "_write", write)
    return store


def _sport(**kw):
    base = {"id": "football", "name": "Football", "available": True,
            "error": None, "fixtures": [{"id": "f1"}], "data_through": "2026-12-09"}
    base.update(kw)
    return base


# ------------------------------------------------------------------ detection

def test_stale_sport_neutralised_to_updating():
    out = selfheal.check_sport(_sport(available=False, error=OLD_ERROR), loaded=True)
    assert out["status"] == "degraded"
    assert out["remedy"] == "neutralise_stale_error"
    assert out["message"] == selfheal.UPDATING_MESSAGE
    assert OLD_ERROR not in out["message"]


def test_cold_start_waits_never_crashes():
    out = selfheal.check_sport(_sport(available=False, error=OLD_ERROR), loaded=False)
    assert out["status"] == "down"
    assert out["remedy"] == "wait_cold_start"
    assert out["message"] == selfheal.UPDATING_MESSAGE


def test_429_backs_off_and_uses_cache():
    out = selfheal.check_sport(_sport(error="429 Too Many Requests"), loaded=True)
    assert out["remedy"] == "backoff_use_cache"
    assert "cached" in out["message"]


def test_empty_fixtures_gives_updating_not_fatal_error():
    out = selfheal.check_sport(_sport(fixtures=[]), loaded=True)
    assert out["status"] == "degraded"
    assert out["remedy"] == "retry_espn_once"
    assert out["message"] == selfheal.UPDATING_MESSAGE
    assert "fatal" not in out["message"].lower()


def test_healthy_sport_is_ok():
    out = selfheal.check_sport(_sport(), loaded=True)
    assert out["status"] == "ok" and out["remedy"] is None


def test_health_check_logs_and_applies_safe_fixes(fake_store):
    out = selfheal.health_check(
        {"football": _sport(available=False, error=OLD_ERROR),
         "basketball": _sport(id="basketball")}, loaded=True)
    assert out["overall"] == "degraded"
    assert any(f["remedy"] == "neutralise_stale_error" and f["applied"] for f in out["auto_fixes"])
    assert fake_store[selfheal.HEALTH_LOG_FILE][-1]["overall"] == "degraded"
    # Only safe remedies are ever applied.
    assert all(f["remedy"] in selfheal.ALLOWED_REMEDIES for f in out["auto_fixes"])


# ------------------------------------------------------------------ auto-update

def test_update_check_ready_only_when_tests_pass(fake_store):
    out = selfheal.update_check("aaa111", "bbb222", ["app/main.py"],
                                test_count=295, tests_passed=295, tests_failed=0)
    assert out["status"] == "ready_to_deploy" and out["ready_to_deploy"] is True
    assert out["auto_deploy"] is False  # never auto-deploys, by rule


def test_update_check_not_ready_when_tests_fail(fake_store):
    out = selfheal.update_check("aaa111", "bbb222", ["app/main.py"],
                                test_count=295, tests_passed=294, tests_failed=1)
    assert out["status"] == "not_ready" and out["ready_to_deploy"] is False


def test_update_check_up_to_date_when_same_sha(fake_store):
    out = selfheal.update_check("aaa111", "aaa111", [])
    assert out["status"] == "up_to_date" and out["ready_to_deploy"] is False


# ------------------------------------------------------------------ emergency

def test_pause_stops_auto_fix(fake_store):
    selfheal.pause()
    out = selfheal.health_check({"football": _sport(available=False, error=OLD_ERROR)}, loaded=True)
    assert out["auto_paused"] is True
    assert all(f["applied"] is False for f in out["auto_fixes"])
    resumed = selfheal.resume()
    assert resumed["auto_paused"] is False
    out2 = selfheal.health_check({"football": _sport(available=False, error=OLD_ERROR)}, loaded=True)
    assert any(f["applied"] for f in out2["auto_fixes"])


def test_rollback_restores_snapshot_and_logs(fake_store, monkeypatch):
    restored = {}

    def fake_put(key, body):
        restored[key] = body

    monkeypatch.setattr(snapshot, "put", fake_put)
    saved = {"/api/sports": [1700000000, "[{\"id\": \"football\"}]"],
             "/api/sports/football": [1700000000, "{\"id\": \"football\"}"]}
    out = selfheal.rollback(saved)
    assert out["restored"] is True and out["entries"] == 2
    assert out["label"] == "last known-good snapshot"
    assert restored["/api/sports"] == "[{\"id\": \"football\"}]"
    assert fake_store[selfheal.STATE_FILE]["rollbacks"] == 1


def test_rollback_with_nothing_to_restore_changes_nothing(fake_store):
    out = selfheal.rollback({})
    assert out["restored"] is False and "error" in out


def test_redeploy_never_deploys_itself(fake_store):
    out = selfheal.redeploy()
    assert out["deployed_by_app"] is False
    assert any("Render" in s for s in out["steps"])
    assert any("Deploy latest commit" in s for s in out["steps"])


def test_emergency_status_logs_actions(fake_store):
    selfheal.pause()
    selfheal.resume()
    status = selfheal.emergency_status()
    assert status["auto_mode"] == "automatic"
    assert status["actions_logged"] == 2
    assert status["last_emergency_action"]["action"] == "resume"


def test_emergency_page_plain_english_buttons(fake_store):
    selfheal.health_check({"football": _sport(available=False, error=OLD_ERROR)}, loaded=True)
    page = selfheal.emergency_page()
    assert page["title"].startswith("Emergency")
    assert any(b["id"] == "rollback" for b in page["buttons"])
    assert any(b["id"] == "pause" for b in page["buttons"])
    assert page["broken"][0]["sport"] == "football"
    assert "locked prediction" in page["plain_english"]


# ------------------------------------------------------------------ routes

def _client(monkeypatch, tmp_path):
    monkeypatch.setattr("app.config.settings.cache_dir", tmp_path)
    app = create_app(load_data=False, access_key="")
    return TestClient(app), app


def test_emergency_routes_live(monkeypatch, tmp_path, fake_store):
    client, app = _client(monkeypatch, tmp_path)
    with client:
        page = client.get("/api/emergency")
        assert page.status_code == 200
        assert page.json()["title"].startswith("Emergency")
        status = client.get("/api/emergency/status")
        assert status.status_code == 200 and status.json()["auto_mode"] == "automatic"
        paused = client.post("/api/emergency/pause")
        assert paused.status_code == 200 and paused.json()["auto_paused"] is True
        resumed = client.post("/api/emergency/resume")
        assert resumed.status_code == 200 and resumed.json()["auto_paused"] is False
        redeploy = client.post("/api/emergency/redeploy")
        assert redeploy.status_code == 200 and redeploy.json()["deployed_by_app"] is False
        health = client.get("/api/selfheal/health")
        assert health.status_code == 200 and "sports_total" in health.json()


def test_selfheal_check_and_update_check_routes(monkeypatch, tmp_path, fake_store):
    client, app = _client(monkeypatch, tmp_path)
    with client:
        check = client.post("/api/selfheal/check")
        assert check.status_code == 200 and check.json()["overall"] in ("ok", "degraded", "down")
        upd = client.post("/api/selfheal/update-check", json={
            "current_sha": "aaa111", "latest_sha": "bbb222",
            "changed_files": ["app/main.py"], "test_count": 10,
            "tests_passed": 10, "tests_failed": 0})
        assert upd.status_code == 200
        assert upd.json()["status"] == "ready_to_deploy"
        assert upd.json()["auto_deploy"] is False
