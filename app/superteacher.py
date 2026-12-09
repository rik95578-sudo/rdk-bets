"""SUPER AI Teacher: grade, re-weight and autocorrect after every game.

The Teacher reads the locked accuracy record, grades each ensemble model
from the outcomes it actually called, pauses weak models, re-checks Safe
Acca legs against the live board before kick-off, and logs every correction
with what changed and why. Nothing here changes a locked prediction — locks
are frozen. It changes what the system trusts *next*.

State lives in ``superteacher_state.json`` via ``app.storage`` (Postgres
mirror when DATABASE_URL is set), so corrections survive deploys.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app import storage
from app.ensemble import MODEL_NAMES, PRIOR_WEIGHTS, learn_weights

STATE_FILE = "superteacher_state.json"
MAX_CORRECTIONS = 500


def _read(default):
    return storage.read(STATE_FILE, default)


def _write(value) -> None:
    storage.write(STATE_FILE, value)


def _state() -> dict:
    return _read({"weights": dict(PRIOR_WEIGHTS), "paused": [], "corrections": [],
                  "runs": 0, "last_run": None, "model_results": {}})


def _log(state: dict, kind: str, what: str, why: str) -> None:
    state.setdefault("corrections", []).append({
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": kind, "what": what, "why": why,
    })
    state["corrections"] = state["corrections"][-MAX_CORRECTIONS:]


def teach_from_model_results(model_results: dict) -> dict:
    """One teaching run from per-model graded outcomes.

    ``model_results`` maps model name -> {"n": games, "correct": right}.
    Returns the new weights, paused models and the corrections logged.
    """
    state = _state()
    before = dict(state.get("weights") or {})
    learned = learn_weights(model_results, prior=before)
    state["weights"] = learned["weights"]
    state["paused"] = learned["paused"]
    state["model_results"] = learned["graded"]
    for row in learned["paused"]:
        _log(state, "pause", f"Paused model {row['model']}",
             f"{row['hit_pct']}% right over {row['n']} graded games — under 40%. "
             "Its vote is now 0 until it earns its way back.")
    moved = [(m, before.get(m, 0), learned["weights"][m])
             for m in MODEL_NAMES if abs(learned["weights"][m] - before.get(m, 0)) >= 0.01]
    for name, old, new in sorted(moved, key=lambda r: -abs(r[2] - r[1]))[:5]:
        _log(state, "reweight", f"{name} weight {old:.3f} → {new:.3f}",
             "Re-weighted from its graded hit rate against the locked record.")
    state["runs"] = int(state.get("runs") or 0) + 1
    state["last_run"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(state)
    return {"weights": state["weights"], "paused": state["paused"],
            "corrections_logged": len(moved) + len(learned["paused"]),
            "runs": state["runs"]}


def teach_from_accuracy() -> dict:
    """Teach from the locked record itself: compare each confidence
    bracket's stated confidence with what actually landed, and log the
    calibration correction. No per-model outcomes are invented — if a
    bracket has under 5 graded games, it is reported as too few to learn."""
    from app import accuracy

    summary = accuracy.accuracy_summary()
    state = _state()
    learned = []
    for row in summary.get("by_confidence") or []:
        if row.get("n", 0) < 5 or row.get("stated_avg") is None or row.get("actual_pct") is None:
            continue
        factor = row.get("factor") or 1.0
        if abs(factor - 1.0) >= 0.02:
            learned.append({"bracket": row["bracket"], "n": row["n"],
                            "stated_avg": row["stated_avg"], "actual_pct": row["actual_pct"],
                            "factor": factor})
            _log(state, "calibration",
                 f"{row['bracket']} confidence ×{factor}: stated {row['stated_avg']}% "
                 f"landed {row['actual_pct']}% over {row['n']} games",
                 "Calibration from the locked record — future displayed "
                 "confidence in this bracket is scaled by this factor.")
    state["runs"] = int(state.get("runs") or 0) + 1
    state["last_run"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(state)
    return {"total_graded": summary.get("total"), "result_pct": summary.get("result_pct"),
            "exact_pct": summary.get("exact_pct"), "calibrations": learned,
            "runs": state["runs"]}


def recheck_acca(legs: list, candidates: list) -> dict:
    """Re-check Safe Acca legs against the current board before kick-off.

    A leg survives only if its fixture still has a proved-market candidate
    at 70%+ with no trap flag. Dropped legs name the reason. This is the
    check that stops a stale leg — one that passed hours ago but no longer
    does — from being frozen."""
    from app.superbrain import trap_check

    by_fixture: dict[str, dict] = {}
    for cand in candidates or []:
        key = (str(cand.get("fixture_id")), str(cand.get("key")))
        best = by_fixture.get(key)
        if best is None or float(cand.get("probability") or 0) > float(best.get("probability") or 0):
            by_fixture[key] = cand
    kept, dropped = [], []
    for leg in legs or []:
        cand = by_fixture.get((str(leg.get("fixture_id")), str(leg.get("key"))))
        if cand is None:
            dropped.append({**leg, "reason": "No longer on the board — fixture or market gone."})
            continue
        prob = float(cand.get("probability") or 0)
        if prob < 0.70:
            dropped.append({**leg, "reason": f"Confidence fell to {prob:.0%} — under the 70% floor."})
            continue
        check = trap_check(prob, cand.get("sharp_prob"), cand.get("best_odds") or cand.get("book_odds"),
                           cand.get("fair_odds"))
        if check["trap"]:
            dropped.append({**leg, "reason": f"Trap flagged: {check['reason']}"})
            continue
        kept.append({**cand, "trap": False})
    state = _state()
    for leg in dropped:
        _log(state, "acca_recheck",
             f"Dropped acca leg {leg.get('fixture_id')} ({leg.get('key')})",
             leg.get("reason") or "Failed the pre-kick-off re-check.")
    if dropped:
        _write(state)
    return {"kept": kept, "dropped": dropped,
            "status": "acca ok" if len(kept) >= 2 else "acca broken — fewer than 2 legs survive the re-check",
            "note": "Legs are re-checked against the live board, never trusted from hours ago."}


def status() -> dict:
    state = _state()
    return {"runs": state.get("runs", 0), "last_run": state.get("last_run"),
            "weights": state.get("weights") or {}, "paused": state.get("paused") or [],
            "model_results": state.get("model_results") or {},
            "corrections": list(reversed(state.get("corrections") or []))[:50],
            "note": "The Teacher changes what the system trusts next — never a locked prediction."}
