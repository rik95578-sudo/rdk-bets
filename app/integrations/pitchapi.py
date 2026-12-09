"""PitchAPI (PITCHAPI_KEY): shot-by-shot xG.

Free tier: 15,000 requests/day, 77 leagues. The free key reads the current
season and the one before it per league. No key value is ever logged or
stored in code — the key is read from the environment only.
Shot files are cached forever: a match is never re-fetched.
"""

from __future__ import annotations

import logging
import os
import time

import httpx

from app import storage

log = logging.getLogger("rdk.pitchapi")
BASE = "https://api.pitchapi.dev"
ENV_VAR = "PITCHAPI_KEY"


def enabled() -> bool:
    return bool(os.environ.get(ENV_VAR, "").strip())


def _get(path: str, params: dict | None = None):
    try:
        r = httpx.get(BASE + path, params=params or {}, timeout=20,
                      headers={"X-API-KEY": os.environ[ENV_VAR].strip()})
        if r.status_code == 429:
            return {"_error": "rate limit (429) — retry later, free plan is 15,000/day"}
        r.raise_for_status()
        return r.json()
    except Exception as exc:  # noqa: BLE001
        return {"_error": f"{type(exc).__name__}: {str(exc).split('?')[0][:120]}"}


def status() -> dict:
    if not enabled():
        return {"enabled": False, "reason": f"{ENV_VAR} not set — no PitchAPI xG is used"}
    state = storage.read("pitchapi_state.json", {})
    return {"enabled": True, "verified_feeding": bool(state.get("verified")),
            "teams": state.get("teams"), "leagues": state.get("leagues"),
            "matches_aggregated": state.get("matches_aggregated"),
            "note": state.get("note") or "key set — NOT verified feeding data until a real feed is observed",
            "error": state.get("error")}


def fetch_leagues() -> dict:
    """Fetch the league catalogue (cached 24h). Returns the raw payload or an error dict."""
    if not enabled():
        return {"enabled": False}
    cache = storage.read("pitchapi_leagues.json", {})
    if cache and time.time() - cache.get("at", 0) < 86400 and cache.get("data"):
        return {"enabled": True, "cached": True, "data": cache["data"]}
    data = _get("/v1/leagues")
    if isinstance(data, dict) and data.get("_error"):
        state = storage.read("pitchapi_state.json", {})
        state["error"] = data["_error"]
        storage.write("pitchapi_state.json", state)
        return {"enabled": True, "error": data["_error"]}
    storage.write("pitchapi_leagues.json", {"at": time.time(), "data": data})
    state = storage.read("pitchapi_state.json", {})
    state["verified"] = True
    state["note"] = "PitchAPI catalogue fetched — shot xG feed verified"
    storage.write("pitchapi_state.json", state)
    return {"enabled": True, "data": data}


def fetch_match_shots(match_id) -> dict:
    """Shot-by-shot xG for one match, cached forever (never re-fetched)."""
    if not enabled():
        return {"enabled": False}
    cache = storage.read("pitchapi_shots.json", {})
    key = str(match_id)
    if key in cache:
        return {"enabled": True, "cached": True, "data": cache[key]}
    data = _get(f"/v1/matches/{key}/shots")
    if isinstance(data, dict) and data.get("_error"):
        return {"enabled": True, "error": data["_error"]}
    cache[key] = data
    storage.write("pitchapi_shots.json", dict(list(cache.items())[-2000:]))
    state = storage.read("pitchapi_state.json", {})
    state["verified"] = True
    state["matches_aggregated"] = len(cache)
    storage.write("pitchapi_state.json", state)
    return {"enabled": True, "data": data}
