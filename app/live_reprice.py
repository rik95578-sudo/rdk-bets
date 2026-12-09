"""Live in-play re-pricing.

When a live feed event changes a game — a goal (score change), a game
finishing, or a clock milestone — the pre-match probabilities are
re-priced from the new score and the time left. The adjustment is a
labelled estimate, not a new model: each goal of difference moves the
leader's win probability by a fixed, stated amount, scaled by how much
time is left. Every re-price is logged with the before/after numbers so
the change is auditable.

Red cards and injuries are NOT claimed from the ESPN scoreboard feed —
it does not carry them — so they are reported as "not in this feed"
rather than guessed.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app import storage

LOG_FILE = "live_reprice_log.json"
GOAL_SHIFT = 0.15  # win-probability shift per goal of difference, at full time left


def detect_events(previous: list, current: list) -> list[dict]:
    """Compare two live snapshots (as returned by app.live.view()['events']).
    Returns goal / finish events only — score changes and state changes."""
    prev = {(e.get("sport"), e.get("home"), e.get("away")): e for e in previous or []}
    out = []
    for ev in current or []:
        key = (ev.get("sport"), ev.get("home"), ev.get("away"))
        old = prev.get(key)
        if old is None:
            continue
        try:
            oh, oa = int(old.get("score_home") or 0), int(old.get("score_away") or 0)
            nh, na = int(ev.get("score_home") or 0), int(ev.get("score_away") or 0)
        except (TypeError, ValueError):
            continue
        if (nh, na) != (oh, oa):
            scorer = ev.get("home") if nh > oh else ev.get("away") if na > oa else None
            out.append({"type": "goal", "sport": ev.get("sport"), "home": ev.get("home"),
                        "away": ev.get("away"), "score": f"{nh}-{na}",
                        "scorer": scorer, "clock": ev.get("clock") or ev.get("detail")})
        if old.get("state") == "in" and ev.get("state") == "post":
            out.append({"type": "finished", "sport": ev.get("sport"), "home": ev.get("home"),
                        "away": ev.get("away"), "score": f"{nh}-{na}"})
    return out


def _time_left_factor(clock: str | None, sport: str) -> float:
    """Fraction of the game left, from the clock string if parseable.
    Football: 90' clock. Unknown clock -> 0.5 (half the game left)."""
    if not clock:
        return 0.5
    import re

    m = re.search(r"(\d+)", str(clock))
    if not m:
        return 0.5
    minute = int(m.group(1))
    total = 90 if sport == "football" else 48 if sport == "basketball" else 60
    return max(0.05, min(1.0, 1.0 - minute / total))


def reprice(pred: dict, score_home: int, score_away: int, clock: str | None = None,
            sport: str = "football") -> dict:
    """Re-price a 1X2 prediction from a live score. ``pred`` is the
    pre-match (home, draw, away) triple. The leader gains GOAL_SHIFT per
    goal of difference, scaled by time left; the draw probability shrinks
    as the game goes on and a leader exists."""
    outcomes = {o["key"]: float(o["probability"]) for o in (pred.get("outcomes") or [])}
    home_p = outcomes.get("home", 1 / 3)
    draw_p = outcomes.get("draw", 1 / 3)
    away_p = outcomes.get("away", 1 / 3)
    diff = score_home - score_away
    factor = _time_left_factor(clock, sport)
    shift = GOAL_SHIFT * abs(diff) * factor
    if diff > 0:
        home_p = min(0.97, home_p + shift)
        away_p = max(0.01, away_p - shift * 0.7)
    elif diff < 0:
        away_p = min(0.97, away_p + shift)
        home_p = max(0.01, home_p - shift * 0.7)
    if diff != 0:
        draw_p = max(0.02, draw_p * (1.0 - 0.5 * factor))
    total = home_p + draw_p + away_p
    return {
        "home": round(home_p / total, 4), "draw": round(draw_p / total, 4),
        "away": round(away_p / total, 4),
        "score": f"{score_home}-{score_away}", "clock": clock,
        "shift": round(shift, 3),
        "method": "Labelled estimate: each goal of difference moves the leader "
                  f"by {GOAL_SHIFT} × time left ({factor:.2f}). Not a re-fit model.",
        "red_cards": "not in this feed — the ESPN scoreboard does not carry red cards, so none are claimed",
        "injuries": "not in this feed — in-play injuries are not carried, so none are claimed",
    }


def log_reprice(event: dict, before: dict, after: dict) -> None:
    log = storage.read(LOG_FILE, [])
    log.append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "event": event, "before": before, "after": after})
    storage.write(LOG_FILE, log[-200:])


def recent(limit: int = 20) -> list[dict]:
    return list(reversed(storage.read(LOG_FILE, [])))[:limit]
