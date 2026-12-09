"""Sportmonks (SPORTMONKS_KEY): fixtures/results/lineups in free leagues.

Free plan only, small league set. xG is a PAID Sportmonks add-on and is
NOT part of this app — no Sportmonks xG is used or claimed, ever.
Status must say "key set — NOT verified feeding data" until a real feed
is actually observed. No key value is ever logged or stored in code.
"""

from __future__ import annotations

import logging
import os
import time

import httpx

from app import storage

log = logging.getLogger("rdk.sportmonks")
BASE = "https://api.sportmonks.com/v3/football"
ENV_VAR = "SPORTMONKS_KEY"


def enabled() -> bool:
    return bool(os.environ.get(ENV_VAR, "").strip())


def _get(path: str, params: dict | None = None):
    try:
        params = dict(params or {})
        params["api_token"] = os.environ[ENV_VAR].strip()
        r = httpx.get(BASE + path, params=params, timeout=20)
        if r.status_code == 429:
            return {"_error": "rate limit (429) — retry later"}
        r.raise_for_status()
        return r.json()
    except Exception as exc:  # noqa: BLE001
        return {"_error": f"{type(exc).__name__}: {str(exc).split('?')[0][:120]}"}


def status() -> dict:
    if not enabled():
        return {"enabled": False, "reason": f"{ENV_VAR} not set — no Sportmonks data"}
    state = storage.read("sportmonks_state.json", {})
    return {"enabled": True, "verified_feeding": bool(state.get("verified")),
            "note": state.get("note") or "key set — NOT verified feeding data",
            "error": state.get("error"),
            "xg": "NOT used — Sportmonks xG is a paid add-on and stays off"}


def fetch_fixtures(date_from: str | None = None) -> dict:
    """Fetch fixtures for a date range (cached 1h). Verifies the feed."""
    if not enabled():
        return {"enabled": False}
    cache = storage.read("sportmonks_fixtures.json", {})
    if cache and time.time() - cache.get("at", 0) < 3600 and cache.get("data"):
        return {"enabled": True, "cached": True, "data": cache["data"]}
    params = {}
    if date_from:
        params["date_from"] = date_from
    data = _get("/fixtures", params)
    if isinstance(data, dict) and data.get("_error"):
        state = storage.read("sportmonks_state.json", {})
        state["error"] = data["_error"]
        storage.write("sportmonks_state.json", state)
        return {"enabled": True, "error": data["_error"]}
    storage.write("sportmonks_fixtures.json", {"at": time.time(), "data": data})
    state = storage.read("sportmonks_state.json", {})
    state["verified"] = True
    state["note"] = "Sportmonks feed verified — fixtures/results/lineups in free leagues"
    storage.write("sportmonks_state.json", state)
    return {"enabled": True, "data": data}
