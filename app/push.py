"""Web Push alerts for the home-screen app (iOS 16.4+), plus in-app alert badges.

VAPID keys come from env vars set on Render (never committed):
  VAPID_PUBLIC_KEY   base64url uncompressed public key (for the browser)
  VAPID_PRIVATE_KEY  base64url raw private key
Subscriptions live on the temporary disk, so the app re-subscribes on every open.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone

from app.godmode import _read, _write

log = logging.getLogger("rdk.push")
_lock = threading.Lock()
PICK_ALERT = 0.75
EDGE_ALERT = 0.10


def public_key() -> str:
    return os.environ.get("VAPID_PUBLIC_KEY", "").strip()


def enabled() -> bool:
    return bool(public_key() and os.environ.get("VAPID_PRIVATE_KEY", "").strip())


def subscribe(sub: dict) -> int:
    if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://"):
        raise ValueError("bad subscription")
    with _lock:
        subs = _read("push_subs.json", {})
        subs[sub["endpoint"]] = sub
        _write("push_subs.json", subs)
        return len(subs)


def _send(sub: dict, payload: dict) -> bool:
    from pywebpush import WebPushException, webpush

    try:
        webpush(subscription_info=sub, data=json.dumps(payload),
                vapid_private_key=os.environ["VAPID_PRIVATE_KEY"].strip(),
                vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:alerts@rdk-bets.invalid")}, ttl=3600)
        return True
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            with _lock:
                subs = _read("push_subs.json", {})
                subs.pop(sub.get("endpoint"), None)
                _write("push_subs.json", subs)
        log.info("push failed: %s", status or exc)
        return False


def broadcast(payload: dict) -> int:
    if not enabled():
        return 0
    sent = 0
    for sub in list(_read("push_subs.json", {}).values()):
        sent += 1 if _send(sub, payload) else 0
    return sent


def check_alerts(cands: list[dict]) -> list[dict]:
    """New 75%+ picks or 10%+ edges become alerts (badge always, push when configured)."""
    seen = _read("alerts_seen.json", {})
    alerts = _read("alerts.json", [])
    new = []
    for c in cands:
        hot_pick = c["probability"] >= PICK_ALERT and c["key"] != "draw"
        hot_edge = EDGE_ALERT <= (c.get("edge") or 0) <= 0.5 and c["probability"] >= 0.25
        if not (hot_pick or hot_edge):
            continue
        key = f"{c['fixture_id']}|{c['key']}|{'p' if hot_pick else 'e'}"
        if key in seen:
            continue
        seen[key] = 1
        item = {"title": "RDK BETS: " + ("75%+ pick" if hot_pick else "10%+ value"),
                "body": f"{c['selection']} · {c['home']} v {c['away']} · {c['probability'] * 100:.0f}%"
                        + (f" · edge {c['edge'] * 100:.0f}%" if hot_edge else ""),
                "fixture_id": c["fixture_id"], "start_time": c.get("start_time"),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        new.append(item)
    if new:
        alerts = (new + alerts)[:60]
        _write("alerts.json", alerts)
        _write("alerts_seen.json", seen)
        if len(new) <= 8:
            for item in new:
                broadcast(item)
        else:
            broadcast({"title": "RDK BETS", "body": f"{len(new)} new high-confidence picks and value bets", "fixture_id": None})
    return new


def recent_alerts() -> list[dict]:
    return _read("alerts.json", [])
