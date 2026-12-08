"""Persistent storage with a local-disk fallback.

Render's free disk is wiped on every deploy or sleep. When DATABASE_URL (Postgres,
e.g. Supabase's session pooler) is set, small JSON documents (pick log, settled
results, push subscriptions, alerts, odds history) are mirrored to a key-value
table and odds snapshots go to their own table for steam / reverse-line-movement
and CLV queries. If the database is missing or unreachable everything keeps
working from local files, and the status endpoint says so.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

from app.config import settings

log = logging.getLogger("rdk.storage")
_lock = threading.Lock()
_state = {"backend": "local", "error": None, "last_ok": None, "checked": 0.0, "hydrated": set()}

SCHEMA = """
CREATE TABLE IF NOT EXISTS rdk_kv (
  key text PRIMARY KEY,
  value jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rdk_odds_snapshots (
  id bigserial PRIMARY KEY,
  taken_at timestamptz NOT NULL DEFAULT now(),
  fixture_id text NOT NULL,
  sport text,
  market text NOT NULL,
  selection text NOT NULL,
  book text NOT NULL,
  price double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS rdk_odds_fix ON rdk_odds_snapshots (fixture_id, market, selection, taken_at);
"""


def _url() -> str:
    return os.environ.get("DATABASE_URL", "").strip()


def enabled() -> bool:
    return bool(_url())


def _connect():
    import psycopg  # lazy: only when DATABASE_URL is set

    return psycopg.connect(_url(), connect_timeout=8, autocommit=True, prepare_threshold=None)


def _ok() -> None:
    _state.update(backend="postgres", error=None, last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def _fail(exc: Exception) -> None:
    # Never log the URL; psycopg errors can include the host but not the password.
    _state.update(backend="local", error=type(exc).__name__ + ": " + str(exc).split("\n")[0][:160])
    log.warning("database unavailable, using local files: %s", _state["error"])


def init() -> bool:
    if not enabled():
        return False
    try:
        with _connect() as conn:
            conn.execute(SCHEMA)
        _ok()
        return True
    except Exception as exc:  # noqa: BLE001
        _fail(exc)
        return False


def status() -> dict:
    return {"configured": enabled(), "backend": _state["backend"], "last_ok": _state["last_ok"], "error": _state["error"]}


def _local(name: str):
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    return settings.cache_dir / name


def read(name: str, default):
    path = _local(name)
    if enabled() and name not in _state["hydrated"]:
        # First read after a restart: pull the saved copy from the database.
        _state["hydrated"].add(name)
        try:
            with _connect() as conn:
                row = conn.execute("SELECT value FROM rdk_kv WHERE key = %s", (name,)).fetchone()
            _ok()
            if row is not None:
                with _lock:
                    path.write_text(json.dumps(row[0]))
                return row[0]
        except Exception as exc:  # noqa: BLE001
            _fail(exc)
    try:
        return json.loads(path.read_text())
    except Exception:  # noqa: BLE001
        return default


def write(name: str, value) -> None:
    text = json.dumps(value)
    with _lock:
        _local(name).write_text(text)
    if not enabled():
        return
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO rdk_kv (key, value, updated_at) VALUES (%s, %s::jsonb, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()", (name, text))
        _ok()
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


def add_snapshots(rows: list[tuple]) -> int:
    """rows: (fixture_id, sport, market, selection, book, price)."""
    if not rows or not enabled():
        return 0
    try:
        with _connect() as conn, conn.cursor() as cur:
            cur.executemany("INSERT INTO rdk_odds_snapshots (fixture_id, sport, market, selection, book, price) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", rows)
            # Keep the free database small: drop snapshots older than 45 days.
            cur.execute("DELETE FROM rdk_odds_snapshots WHERE taken_at < now() - interval '45 days'")
        _ok()
        return len(rows)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)
        return 0


def snapshot_series(since_hours: float = 240.0) -> list[tuple]:
    """(fixture_id, sport, market, selection, book, price, taken_at) ordered by time."""
    if not enabled():
        return []
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT fixture_id, sport, market, selection, book, price, taken_at FROM rdk_odds_snapshots "
                "WHERE taken_at > now() - (%s || ' hours')::interval ORDER BY taken_at", (str(since_hours),)).fetchall()
        _ok()
        return rows
    except Exception as exc:  # noqa: BLE001
        _fail(exc)
        return []
