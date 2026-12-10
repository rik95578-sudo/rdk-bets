"""Tests for app.fastupdate — event log, pre-warm, keep-alive, delta summary."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import fastupdate


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    """Isolate fastupdate from real disk/Postgres with an in-memory store."""
    store = {}

    def fake_read(name, default):
        return store.get(name, default)

    def fake_write(name, value):
        store[name] = value

    monkeypatch.setattr("app.storage.read", fake_read)
    monkeypatch.setattr("app.storage.write", fake_write)
    fastupdate._reset()
    yield store
    fastupdate._reset()


def _iso_now(minus_seconds=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=minus_seconds)).isoformat()


def test_record_event_shape():
    event = fastupdate.record_event("goal", "fx-1", {"home": 2, "away": 1})
    assert event["seq"] == 1
    assert event["kind"] == "goal"
    assert event["fixture_id"] == "fx-1"
    assert event["data"] == {"home": 2, "away": 1}
    assert isinstance(event["ts"], str) and "T" in event["ts"]


def test_record_event_seq_increments():
    first = fastupdate.record_event("score", "fx-1", {})
    second = fastupdate.record_event("score", "fx-2", {})
    third = fastupdate.record_event("odds_move", "fx-1", {})
    assert (first["seq"], second["seq"], third["seq"]) == (1, 2, 3)


def test_record_event_persists_and_seq_survives_reload(fake_storage):
    fastupdate.record_event("goal", "fx-1", {})
    fastupdate.record_event("goal", "fx-2", {})
    assert "autolearn_events.json" in fake_storage
    assert len(fake_storage["autolearn_events.json"]) == 2
    fastupdate._reset()  # drop the in-memory cache, forcing a reload from storage
    resumed = fastupdate.record_event("goal", "fx-3", {})
    assert resumed["seq"] == 3


def test_event_log_caps_at_500():
    for i in range(505):
        fastupdate.record_event("score", f"fx-{i}", {})
    result = fastupdate.events_since(0)
    assert len(result["events"]) == 500
    assert result["events"][0]["seq"] == 6
    assert result["events"][-1]["seq"] == 505
    assert result["latest_seq"] == 505


def test_events_since_filters_correctly():
    for i in range(5):
        fastupdate.record_event("score", f"fx-{i}", {})
    result = fastupdate.events_since(2)
    assert [e["seq"] for e in result["events"]] == [3, 4, 5]
    assert result["latest_seq"] == 5


def test_events_since_beyond_latest_is_empty():
    fastupdate.record_event("score", "fx-1", {})
    result = fastupdate.events_since(99)
    assert result == {"events": [], "latest_seq": 1}


def test_warmup_seconds_math():
    assert fastupdate.warmup_seconds(
        "2026-12-10T00:00:00+00:00", "2026-12-10T00:01:30+00:00") == 90.0
    assert fastupdate.warmup_seconds(
        "2026-12-10T00:00:00+00:00", "2026-12-10T00:00:00.5+00:00") == 0.5


def test_warmup_seconds_returns_none_on_bad_input():
    assert fastupdate.warmup_seconds("not-a-date", "2026-12-10T00:00:00+00:00") is None
    assert fastupdate.warmup_seconds(None, None) is None
    assert fastupdate.warmup_seconds("", "") is None


def test_record_warmup_and_status_round_trip(fake_storage):
    started = "2026-12-10T00:00:00+00:00"
    finished = "2026-12-10T00:02:00+00:00"
    record = fastupdate.record_warmup(started, finished, sports_loaded=6, fixtures=262, history_rows=4612)
    assert record["seconds"] == 120.0
    assert record["sports_loaded"] == 6
    assert fake_storage["autolearn_warmup.json"] == record
    status = fastupdate.warmup_status()
    assert status == {
        "warmed": True,
        "seconds": 120.0,
        "sports_loaded": 6,
        "fixtures": 262,
        "history_rows": 4612,
        "last_warmup": finished,
    }


def test_warmup_status_default_when_never_warmed():
    assert fastupdate.warmup_status() == {
        "warmed": False,
        "seconds": None,
        "sports_loaded": 0,
        "fixtures": 0,
        "history_rows": 0,
        "last_warmup": None,
    }


def test_keepalive_alive_for_recent_ping():
    result = fastupdate.keepalive_status(_iso_now(minus_seconds=10))
    assert result["alive"] is True
    assert 0 < result["next_ping_in_seconds"] <= 240
    assert "Render" in result["guidance"] and "free tier" in result["guidance"]


def test_keepalive_false_for_stale_or_missing_ping():
    stale = fastupdate.keepalive_status(_iso_now(minus_seconds=600))
    assert stale["alive"] is False
    assert stale["next_ping_in_seconds"] == 0.0
    missing = fastupdate.keepalive_status(None)
    assert missing["alive"] is False
    assert "Render" in missing["guidance"] and "free tier" in missing["guidance"]
    assert "240" in missing["guidance"]
    assert fastupdate.keepalive_status("not-a-date")["alive"] is False


def test_summarise_delta_counts():
    events = [
        {"kind": "score", "fixture_id": "fx-2"},
        {"kind": "goal", "fixture_id": "fx-1"},
        {"kind": "goal", "fixture_id": "fx-1"},
        {"kind": "odds_move", "fixture_id": "fx-1"},
        {"kind": "reprice", "fixture_id": "fx-3"},
        {"kind": "lineup", "fixture_id": "fx-2"},
        {"kind": "injury", "fixture_id": "fx-2"},
        {"kind": "red_card", "fixture_id": "fx-3"},
        {"kind": "health", "fixture_id": None},
    ]
    assert fastupdate.summarise_delta(events) == {
        "scores_changed": 3,
        "odds_changed": 2,
        "lineups_changed": 2,
        "fixtures": ["fx-1", "fx-2", "fx-3"],
    }


def test_summarise_delta_empty_input():
    assert fastupdate.summarise_delta([]) == {
        "scores_changed": 0, "odds_changed": 0, "lineups_changed": 0, "fixtures": [],
    }
    assert fastupdate.summarise_delta(None)["fixtures"] == []


def test_filter_guard_present_in_app_js():
    app_js = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js"
    text = app_js.read_text(encoding="utf-8")
    assert "function preserveCompetition()" in text
    assert "function restoreCompetition()" in text
    assert "preserveCompetition();" in text  # called in the refresh path
    assert "restoreCompetition();" in text
    # The guard must stop the refresh path defaulting the competition filter.
    assert "preservedCompetition === undefined" in text


def test_status_shape():
    fastupdate.record_event("health", None, {})
    fastupdate.record_event("goal", "fx-1", {})
    result = fastupdate.status()
    assert set(result) == {"prewarmed", "latest_seq", "events", "keepalive", "filter_guard"}
    assert result["prewarmed"] is False
    assert result["latest_seq"] == 2
    assert result["events"] == 2
    assert result["filter_guard"] is True
    assert result["keepalive"]["alive"] is True  # health event counts as the last ping


def test_status_prewarmed_after_warmup():
    fastupdate.record_warmup("2026-12-10T00:00:00+00:00", "2026-12-10T00:00:30+00:00", 6, 262, 4612)
    result = fastupdate.status()
    assert result["prewarmed"] is True
    assert result["latest_seq"] == 0
    assert result["events"] == 0


def test_record_event_never_raises_on_junk_input():
    event = fastupdate.record_event(None, None, "not-a-dict")
    assert event["kind"] == "health"
    assert event["fixture_id"] is None
    assert event["data"] == {}
    assert event["seq"] == 1
