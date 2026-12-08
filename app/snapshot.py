"""Last-known API responses, so a cold start serves data at once instead of "warming up".

Successful GET /api/* JSON responses (and every fixture prediction the background
cycle computes) are kept in memory and saved to the database (or local disk) every few
minutes. On boot they are loaded before the sports data, and served with an
`X-RDK-Stale: 1` header until fresh data is ready; the web app shows a small
"updating..." badge meanwhile.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict

from app import storage

log = logging.getLogger("rdk.snapshot")
NAME = "api_snapshot.json"
MAX_ENTRIES = 900
MAX_BYTES = 4_000_000
# God Mode and value bets restore their own saved list (godmode.load_cached), so they are not snapshotted here.
SKIP = ("/api/godmode", "/api/value", "/api/live", "/api/push/", "/api/alerts", "/api/chat", "/api/refresh", "/api/status")
_lock = threading.Lock()
_data: "OrderedDict[str, tuple[float, str]]" = OrderedDict()
_dirty = {"flag": False, "saved": 0.0}


def key_for(path: str, query: str) -> str:
    q = "&".join(sorted(p for p in query.split("&") if p and not p.startswith("key="))) if query else ""
    return path + ("?" + q if q else "")


def cacheable(path: str) -> bool:
    return path.startswith("/api/") and not any(path.startswith(s) for s in SKIP)


def put(key: str, body) -> None:
    text = body if isinstance(body, str) else json.dumps(body, default=str)
    with _lock:
        _data[key] = (time.time(), text)
        _data.move_to_end(key)
        while len(_data) > MAX_ENTRIES:
            _data.popitem(last=False)
        _dirty["flag"] = True


def get(key: str) -> tuple[float, str] | None:
    with _lock:
        return _data.get(key)


def load() -> int:
    saved = storage.read(NAME, {})
    with _lock:
        for k, v in sorted(saved.items(), key=lambda kv: kv[1][0] if isinstance(kv[1], list) else 0):
            if isinstance(v, list) and len(v) == 2:
                _data[k] = (float(v[0]), v[1])
    log.info("snapshot loaded: %s responses", len(_data))
    return len(_data)


def save(force: bool = False) -> bool:
    if not (_dirty["flag"] or force):
        return False
    with _lock:
        items = list(_data.items())
        _dirty["flag"] = False
    out, size = {}, 0
    for k, (ts, text) in reversed(items):  # newest first, within the size cap
        size += len(text)
        if size > MAX_BYTES:
            break
        out[k] = [ts, text]
    storage.write(NAME, out)
    _dirty["saved"] = time.time()
    return True


def count() -> int:
    return len(_data)
