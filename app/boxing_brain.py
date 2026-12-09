"""Boxing Brain: a graded fight record with per-fighter learning.

Every graded fight is a real result: predicted winner vs actual winner.
Per-fighter win rates, method accuracy and KO accuracy are earned only
from graded fights. Confidence is capped low until proven — a fighter
with fewer than 5 graded fights caps the brain's confidence at 60%, and
the brain as a whole reports its own hit rate honestly, including when
it has graded nothing yet.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app import storage

STATE_FILE = "boxing_brain.json"
CAP_FEW_FIGHTS = 0.60
CAP_PROVEN = 0.75
MIN_FIGHTS_PROVEN = 10


def _read(default):
    return storage.read(STATE_FILE, default)


def _write(value) -> None:
    storage.write(STATE_FILE, value)


def _state() -> dict:
    return _read({"fighters": {}, "fights": [], "graded": 0, "correct": 0})


def grade_fight(fighter_a: str, fighter_b: str, predicted_winner: str,
                actual_winner: str, predicted_method: str | None = None,
                actual_method: str | None = None) -> dict:
    """Grade one fight. ``actual_winner`` is the real result (or "draw").
    Returns the updated brain summary for the two fighters."""
    state = _state()
    fighters = state.setdefault("fighters", {})
    for name in (fighter_a, fighter_b):
        fighters.setdefault(name, {"fights": 0, "wins": 0, "predicted_wins": 0,
                                   "correct": 0, "ko_correct": 0, "ko_calls": 0})
    key = (fighter_a, fighter_b, predicted_winner, actual_winner)
    if any((f.get("a"), f.get("b")) == (fighter_a, fighter_b) and f.get("predicted") == predicted_winner
           for f in state.get("fights", [])):
        return summary()
    correct = str(predicted_winner or "").strip().lower() == str(actual_winner or "").strip().lower()
    state["graded"] = int(state.get("graded") or 0) + 1
    if correct:
        state["correct"] = int(state.get("correct") or 0) + 1
    for name, won in ((fighter_a, actual_winner == fighter_a), (fighter_b, actual_winner == fighter_b)):
        row = fighters[name]
        row["fights"] += 1
        row["wins"] += 1 if won else 0
        row["correct"] += 1 if (correct and predicted_winner == name) or (not correct and predicted_winner != name and actual_winner == name) else 0
        if predicted_winner == name:
            row["predicted_wins"] += 1
    if predicted_method and actual_method:
        winner_row = fighters.get(actual_winner)
        if winner_row is not None:
            winner_row["ko_calls"] += 1
            if str(predicted_method).lower().startswith("ko") == str(actual_method).lower().startswith("ko"):
                winner_row["ko_correct"] += 1
    state.setdefault("fights", []).append({
        "a": fighter_a, "b": fighter_b, "predicted": predicted_winner,
        "actual": actual_winner, "predicted_method": predicted_method,
        "actual_method": actual_method, "correct": correct,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    state["fights"] = state["fights"][-500:]
    _write(state)
    return summary()


def confidence_cap(fighter: str) -> float:
    """Max confidence the brain may claim for this fighter."""
    row = _state().get("fighters", {}).get(fighter)
    if not row or row.get("fights", 0) < 5:
        return CAP_FEW_FIGHTS
    if row.get("fights", 0) < MIN_FIGHTS_PROVEN:
        return 0.68
    return CAP_PROVEN


def fighter_summary(name: str) -> dict:
    row = _state().get("fighters", {}).get(name)
    if not row:
        return {"fighter": name, "fights": 0, "wins": 0,
                "confidence_cap": CAP_FEW_FIGHTS,
                "note": "No graded fights for this fighter yet — confidence stays capped."}
    n = row.get("fights", 0)
    return {"fighter": name, "fights": n, "wins": row.get("wins", 0),
            "win_rate": round(row["wins"] / n, 3) if n else None,
            "brain_correct_on_fighter": row.get("correct", 0),
            "ko_accuracy": round(row["ko_correct"] / row["ko_calls"], 3) if row.get("ko_calls") else None,
            "confidence_cap": confidence_cap(name)}


def summary() -> dict:
    state = _state()
    graded, correct = int(state.get("graded") or 0), int(state.get("correct") or 0)
    return {
        "graded": graded, "correct": correct,
        "hit_pct": round(100 * correct / graded, 1) if graded else None,
        "fighters": {name: fighter_summary(name) for name in sorted(state.get("fighters", {}))},
        "recent": list(reversed(state.get("fights", [])))[:20],
        "note": "Confidence is capped at 60% until a fighter has 5 graded fights, "
                "75% once proven over 10+. The brain earns trust fight by fight.",
    }
