"""Locked predictions, grading and calibration.

A prediction is locked before kick-off and never changed afterwards. After
the game finishes it is graded against the real final score — result right
when the pick OR the predicted score called the right home/draw/away
(the fan rule), exact right only when the scoreline matches exactly.

Storage reuses ``app.storage`` (JSON on disk, Postgres mirror when
``DATABASE_URL`` is set). ``_read``/``_write`` are module-level wrappers so
tests can monkeypatch them without touching the disk.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from app import storage

LOCKS_FILE = "locked_predictions.json"
LOG_FILE = "accuracy_log.json"
LESSONS_FILE = "lessons.json"

BRACKETS = ("80+", "70-79", "60-69", "<60")
REASONS = (
    "tooFewGoals", "tooManyGoals", "wrongWinner", "oneGoalSplit",
    "cupBlowout", "lateEvent", "injuryLineupMiss", "xgMismatch",
)

UTC = timezone.utc


def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text[:10])
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _bracket(confidence: float) -> str:
    c = float(confidence)
    if c >= 80:
        return "80+"
    if c >= 70:
        return "70-79"
    if c >= 60:
        return "60-69"
    return "<60"


def _result_of(hg: int, ag: int) -> str:
    return "home" if hg > ag else "away" if ag > hg else "draw"


def _pick_side(pick: str, home: str, away: str) -> str | None:
    p = str(pick or "").strip().lower()
    if p in {"home", "h", home.lower()}:
        return "home"
    if p in {"away", "a", away.lower()}:
        return "away"
    if p in {"draw", "x", "d"}:
        return "draw"
    return None


def lock_prediction(fixture_id, sport, league, home, away, kickoff,
                    predicted_score, pick, confidence, probs=None, markets=None) -> dict:
    """Freeze a prediction before kick-off. Refuses past kick-offs and
    refuses to overwrite an existing lock for the same fixture."""
    start = _parse(kickoff)
    if start is None:
        raise ValueError("kickoff is required and must be a date/time")
    if start <= _now():
        raise ValueError("cannot lock a prediction after kick-off")
    locks = _read(LOCKS_FILE, {})
    key = str(fixture_id)
    if key in locks:
        return locks[key]  # frozen: the first lock stands, unchanged
    lock = {
        "fixture_id": key, "sport": sport, "league": league,
        "home": home, "away": away, "kickoff": start.isoformat(),
        "predicted_score": str(predicted_score), "pick": pick,
        "confidence": float(confidence), "probs": probs or {},
        "markets": markets or {}, "locked_at": _now().isoformat(),
        "graded": False, "result_correct": None, "exact_correct": None,
        "actual_score": None, "market_results": {},
    }
    locks[key] = lock
    _write(LOCKS_FILE, locks)
    return lock


def _market_results(hg: int, ag: int) -> dict:
    total = hg + ag
    return {
        "btts": bool(hg > 0 and ag > 0),
        "over15": total > 1.5, "over25": total > 2.5,
    }


def _classify_miss(predicted: str, actual: str) -> str:
    try:
        ph, pa = (int(x) for x in str(predicted).replace("–", "-").split("-"))
        ah, aa = (int(x) for x in str(actual).split("-"))
    except (ValueError, TypeError):
        return "xgMismatch"
    if _result_of(ph, pa) != _result_of(ah, aa):
        return "wrongWinner"
    if ph + pa < ah + aa:
        return "tooFewGoals"
    if ph + pa > ah + aa:
        return "tooManyGoals"
    return "oneGoalSplit"


def record_lesson(fixture_id, predicted, actual, reason) -> None:
    if reason not in REASONS:
        reason = "xgMismatch"
    lessons = _read(LESSONS_FILE, [])
    lessons.append({
        "fixture_id": str(fixture_id), "predicted": str(predicted),
        "actual": str(actual), "reason": reason,
        "at": _now().isoformat(),
        "learned": "Re-fit this league's goal rate, home advantage and rho on "
                   "the next refresh; do not trust the same total again until "
                   "the re-fit lands.",
    })
    _write(LESSONS_FILE, lessons[-500:])


def _predicted_lambda_total(lock: dict) -> float | None:
    """Total expected goals stored on the lock, if any.

    Locks store their probabilities in ``probs``; callers that priced the
    game from a goal model also store the lambdas there, under
    ``lambda_home``/``lambda_away`` (or ``expected_home``/``expected_away``,
    or a ``lambda_total``/``total_goals`` number). Returns the total, or
    None when the lock carries no lambdas — never invented.
    """
    probs = lock.get("probs") or {}
    if not isinstance(probs, dict):
        return None
    for key in ("lambda_total", "total_goals"):
        value = probs.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    pairs = (("lambda_home", "lambda_away"), ("expected_home", "expected_away"),
             ("expected_goals_home", "expected_goals_away"))
    for home_key, away_key in pairs:
        if probs.get(home_key) is not None and probs.get(away_key) is not None:
            try:
                return float(probs[home_key]) + float(probs[away_key])
            except (TypeError, ValueError):
                return None
    expected = probs.get("expected")
    if isinstance(expected, dict) and expected.get("home") is not None and expected.get("away") is not None:
        try:
            return float(expected["home"]) + float(expected["away"])
        except (TypeError, ValueError):
            return None
    return None


def grade_finished(hub) -> int:
    """Grade every lock whose game should have finished. Never changes the
    locked prediction itself. Returns the number of games newly graded."""
    try:
        from app.godmode import _results_index
    except Exception:  # noqa: BLE001
        return 0
    locks = _read(LOCKS_FILE, {})
    if not locks:
        return 0
    index = _results_index(hub)
    now = _now()
    graded = 0
    for lock in locks.values():
        if lock.get("graded"):
            continue
        start = _parse(lock.get("kickoff"))
        if start is None or now < start + timedelta(hours=2, minutes=30):
            continue
        found = None
        for delta in (0, -1, 1):
            day = (start + timedelta(days=delta)).date().isoformat()
            found = index.get((lock.get("sport"), day, lock.get("home"), lock.get("away")))
            if found:
                break
        if not found:
            if now > start + timedelta(days=6):
                lock["graded"] = True
                lock["result_correct"] = None
                lock["actual_score"] = None
                graded += 1
            continue
        hg, ag, _close = found
        hg, ag = int(hg), int(ag)
        actual = f"{hg}-{ag}"
        predicted = str(lock.get("predicted_score") or "")
        result_correct = False
        try:
            ph, pa = (int(x) for x in predicted.replace("–", "-").split("-"))
            if _result_of(ph, pa) == _result_of(hg, ag):
                result_correct = True
        except (ValueError, TypeError):
            pass
        side = _pick_side(lock.get("pick"), lock.get("home"), lock.get("away"))
        if side is not None and side == _result_of(hg, ag):
            result_correct = True
        exact = False
        try:
            ph, pa = (int(x) for x in predicted.replace("–", "-").split("-"))
            exact = (ph, pa) == (hg, ag)
        except (ValueError, TypeError):
            pass
        markets = _market_results(hg, ag)
        markets["1X2"] = result_correct
        lock.update({"graded": True, "result_correct": result_correct,
                     "exact_correct": exact, "actual_score": actual,
                     "market_results": markets})
        graded += 1
        predicted_lambda = _predicted_lambda_total(lock)
        # Goal-accuracy miss learning: classify, record the lesson (misses
        # only), count the miss reason and move the league's total-goals
        # correction. Never crash grading.
        try:
            from app import goal_accuracy

            goal_accuracy.learn_from_miss(
                lock.get("league") or "", predicted, actual, predicted_lambda,
                fixture_id=lock["fixture_id"], result_correct=result_correct,
                exact_correct=exact, update_goal_bias=False)
        except Exception:  # noqa: BLE001
            pass
        # Super Brain: learn from every graded game, never crash grading.
        # The locked lambdas are passed where the lock stored them, so
        # goal bias is the real mean (actual - predicted) total, not None.
        # learn_from_game owns the goal-bias update (see update_goal_bias
        # above), so the same game is never counted twice.
        try:
            from app import superbrain

            superbrain.learn_from_game(
                lock.get("league") or "", lock.get("home"), lock.get("away"),
                predicted, actual,
                predicted_lambda=predicted_lambda, actual_goals=hg + ag,
                played=start.date() if start is not None else None)
        except Exception:  # noqa: BLE001
            pass
    if graded:
        _write(LOCKS_FILE, locks)
    return graded


def _calibration_factor(stated_avg: float, actual_pct: float, n: int) -> float:
    if n < 5 or not stated_avg:
        return 1.0
    factor = (actual_pct / 100.0) / (stated_avg / 100.0)
    return round(min(1.1, max(0.9, factor)), 3)


def accuracy_summary() -> dict:
    locks = list(_read(LOCKS_FILE, {}).values())
    done = [l for l in locks if l.get("graded") and l.get("result_correct") is not None]
    total = len(done)
    result_n = sum(1 for l in done if l.get("result_correct"))
    exact_n = sum(1 for l in done if l.get("exact_correct"))

    def _pct(n: int, d: int):
        return round(100.0 * n / d, 1) if d else None

    by_league: dict[str, list] = {}
    by_day: dict[str, list] = {}
    by_conf: dict[str, dict] = {b: {"n": 0, "stated": [], "actual": 0} for b in BRACKETS}
    market_counts: dict[str, dict] = {}
    for lock in done:
        by_league.setdefault(str(lock.get("league") or "Unknown"), []).append(lock)
        day = str(lock.get("kickoff") or "")[:10]
        by_day.setdefault(day, []).append(lock)
        bracket = _bracket(lock.get("confidence") or 0)
        bucket = by_conf[bracket]
        bucket["n"] += 1
        bucket["stated"].append(float(lock.get("confidence") or 0))
        bucket["actual"] += 1 if lock.get("result_correct") else 0
        for market, hit in (lock.get("market_results") or {}).items():
            if hit is None:
                continue
            slot = market_counts.setdefault(market, {"n": 0, "won": 0})
            slot["n"] += 1
            slot["won"] += 1 if hit else 0

    return {
        "total": total,
        "result_pct": _pct(result_n, total),
        "exact_pct": _pct(exact_n, total),
        "pending": sum(1 for l in locks if not l.get("graded")),
        "by_league": [
            {"league": k, "n": len(v),
             "result_pct": _pct(sum(1 for l in v if l.get("result_correct")), len(v)),
             "exact_pct": _pct(sum(1 for l in v if l.get("exact_correct")), len(v))}
            for k, v in sorted(by_league.items())],
        "by_day": [
            {"date": k, "n": len(v),
             "result_pct": _pct(sum(1 for l in v if l.get("result_correct")), len(v)),
             "exact_pct": _pct(sum(1 for l in v if l.get("exact_correct")), len(v))}
            for k, v in sorted(by_day.items())],
        "by_market": [
            {"market": k, "n": v["n"], "hit_pct": _pct(v["won"], v["n"])}
            for k, v in sorted(market_counts.items())],
        "by_confidence": [
            {"bracket": b,
             "n": bucket["n"],
             "stated_avg": round(sum(bucket["stated"]) / len(bucket["stated"]), 1) if bucket["stated"] else None,
             "actual_pct": _pct(bucket["actual"], bucket["n"]),
             "factor": _calibration_factor(
                 sum(bucket["stated"]) / len(bucket["stated"]) if bucket["stated"] else 0,
                 _pct(bucket["actual"], bucket["n"]) or 0, bucket["n"])}
            for b, bucket in by_conf.items()],
        "note": "Accuracy is earned only on predictions locked before kick-off "
                "and graded against real final scores. It starts at 0 games and "
                "grows as locks are graded — do not backfill invented history.",
    }


def lessons_summary(limit: int = 50) -> dict:
    lessons = _read(LESSONS_FILE, [])
    counts: dict[str, int] = {}
    for lesson in lessons:
        counts[lesson.get("reason", "xgMismatch")] = counts.get(lesson.get("reason", "xgMismatch"), 0) + 1
    return {
        "total": len(lessons),
        "top_patterns": [{"reason": k, "count": v}
                         for k, v in sorted(counts.items(), key=lambda kv: -kv[1])],
        "recent": list(reversed(lessons[-limit:])),
    }
