"""Game DNA + Time Machine.

Game DNA: every game gets one fingerprint — its lambdas, form gap, xG
gap, sharp-money gap, weather and motivation, each normalised to 0–1
and combined into a single signature string plus a compact visual bar
(12 blocks, one per strand). Two games with the same DNA shape are the
same *kind* of game, even in different leagues — so the brain can learn
from similar games, not just the same teams.

Time Machine: every time a game's prediction is recorded (lock, odds
move, live re-price, Teacher correction), a snapshot is appended to its
timeline. Rewinding a game replays what the model thought at each
moment — what moved, when, and why. Snapshots are only ever recorded
from real events; nothing is backfilled.

Both live in ``gamedna.json`` via ``app.storage`` (Postgres mirror when
DATABASE_URL is set).
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from app import storage

FILE = "gamedna.json"
STRANDS = ("lambda_home", "lambda_away", "form_gap", "xg_gap", "sharp_gap",
           "weather", "motivation", "home_advantage", "btts", "over25",
           "top_score_prob", "confidence")


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def fingerprint(signals: dict) -> dict:
    """Build a DNA signature from real signals. Missing signals are 0.5
    (unknown) and are listed as missing — the fingerprint never hides a gap."""
    strands = {}
    missing = []
    def _v(name, scale=1.0, centre=0.0):
        value = signals.get(name)
        if value is None:
            return 0.5
        return _clamp01(centre + float(value) / scale) if centre else _clamp01(float(value) / scale)

    raw = {
        "lambda_home": _v("lambda_home", 3.0),
        "lambda_away": _v("lambda_away", 3.0),
        "form_gap": _v("form_gap", 10.0, centre=0.5),
        "xg_gap": _v("xg_gap", 2.0, centre=0.5),
        "sharp_gap": _v("sharp_gap", 0.5, centre=0.5),
        "weather": _v("weather"),
        "motivation": _v("motivation"),
        "home_advantage": _v("home_advantage"),
        "btts": _v("btts"),
        "over25": _v("over25"),
        "top_score_prob": _v("top_score_prob", 0.2),
        "confidence": _v("confidence"),
    }
    for name in STRANDS:
        if name not in signals or signals.get(name) is None:
            missing.append(name)
        strands[name] = round(raw[name], 3)
    # Visual bar: 12 blocks, █ for a strong strand, ░ for a weak one.
    bar = "".join("█" if strands[s] >= 0.66 else "▓" if strands[s] >= 0.33 else "░" for s in STRANDS)
    code = hashlib.sha256("|".join(f"{s}:{strands[s]}" for s in STRANDS).encode()).hexdigest()[:12]
    return {"strands": strands, "bar": bar, "code": code, "missing": missing,
            "note": "Missing strands sit at 0.5 (unknown) and are listed — the DNA never pretends to know what it does not."}


def dna_similarity(a: dict, b: dict) -> float:
    """0–1 similarity between two DNA fingerprints (1 = identical shape)."""
    sa, sb = a.get("strands") or {}, b.get("strands") or {}
    if not sa or not sb:
        return 0.0
    diffs = [abs(sa[s] - sb[s]) for s in STRANDS if s in sa and s in sb]
    return round(1.0 - (sum(diffs) / len(diffs) if diffs else 1.0), 3)


def _read(default):
    return storage.read(FILE, default)


def _write(value) -> None:
    storage.write(FILE, value)


def record_snapshot(fixture_id: str, home: str, away: str, kind: str,
                    probs: dict, reason: str, signals: dict | None = None) -> dict:
    """Append one Time Machine snapshot for a game. ``kind`` is lock,
    odds_move, live_reprice, teacher_correction or whatif."""
    data = _read({})
    game = data.setdefault(str(fixture_id), {"home": home, "away": away, "timeline": [], "dna": None})
    snap = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind, "probs": {k: round(float(v), 4) for k, v in (probs or {}).items() if isinstance(v, (int, float))},
            "reason": reason}
    if signals is not None:
        game["dna"] = fingerprint(signals)
        snap["dna_code"] = game["dna"]["code"]
    game["timeline"].append(snap)
    game["timeline"] = game["timeline"][-100:]
    _write(data)
    return snap


def timeline(fixture_id: str) -> dict:
    data = _read({})
    game = data.get(str(fixture_id))
    if not game:
        return {"fixture_id": str(fixture_id), "timeline": [], "dna": None,
                "note": "No snapshots recorded for this game yet — the Time Machine starts when the game is first locked or priced."}
    rows = list(game.get("timeline") or [])
    moves = []
    for prev, cur in zip(rows, rows[1:]):
        for key in ("home", "draw", "away"):
            if key in prev.get("probs", {}) and key in cur.get("probs", {}):
                delta = round(cur["probs"][key] - prev["probs"][key], 3)
                if abs(delta) >= 0.02:
                    moves.append({"at": cur["at"], "kind": cur["kind"], "market": key,
                                  "delta": delta, "reason": cur.get("reason")})
    return {"fixture_id": str(fixture_id), "home": game.get("home"), "away": game.get("away"),
            "dna": game.get("dna"), "timeline": rows, "moves": moves,
            "note": "Rewind the timeline to see what the model thought at each moment — every move names its cause."}
