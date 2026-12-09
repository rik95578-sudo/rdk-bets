"""Held-out goal-accuracy back-test. Writes data/backtest_goals.json.

Same protocol as scripts/backtest.py (football part): per league, train on
matches before 2025-08-01, test 2025-08-01 to 2026-06-15, from the six
football-data.co.uk season zips in data/cache/football/. Nothing is tuned
on the holdout.

Three variants, per league and overall:
  A  static pre-season fit (the baseline — must reproduce ~50% result /
     ~12.4% exact top-1 from data/backtest_results.json).
  B  walk-forward expanding refit: the league is re-fitted every 30 days
     on all games finished before the current 30-day block starts. This is
     the "re-fit after every game" lever in back-test form.
  C  B plus a per-league total-goals correction learned from misses in the
     test window so far (clamped 0.95-1.05, updated only after a game is
     scored — no leakage: a game's correction never uses that game or any
     later game).

What is NOT measured here, and why: the .co.uk CSVs carry no xG, no
scorers and no lineups, so the xG blend and the player/lineup levers
cannot be scored on this corpus. They are reported as "implemented +
unit-tested, unmeasured on this corpus" in RDK_IMPROVEMENTS.md §11 —
never simulated or faked. Measuring them needs per-match shot xG
(PitchAPI) and lineup history (API-Football on a plan covering the
current season).

Run: /tmp/rdk-venv/bin/python scripts/backtest_goals.py
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

from backtest import FOOTBALL_CUTOFF, FOOTBALL_END, MAJOR, _read_football  # noqa: E402
from app.goal_accuracy import update_total_goals_correction  # noqa: E402
from app.models.goals import fit_goals, goal_matrix, outcome_probs, top_scorelines  # noqa: E402
from app.models.metrics import accuracy as _accuracy, log_loss as _log_loss  # noqa: E402

OUT = ROOT / "data" / "backtest_goals.json"
REFIT_DAYS = 30


def _outcome(hg: int, ag: int) -> int:
    if hg > ag:
        return 0
    if hg == ag:
        return 1
    return 2


def split_league(matches: list[dict], cutoff: date = FOOTBALL_CUTOFF,
                 end: date = FOOTBALL_END) -> tuple[list[dict], list[dict]]:
    """Split one league's matches into train (< cutoff) and test ([cutoff, end)).

    The split is purely by date: no test game is ever in the train set.
    """
    train = [m for m in matches if m["date"] < cutoff]
    test = [m for m in matches if cutoff <= m["date"] < end]
    return train, test


def block_start_for(day: date, cutoff: date = FOOTBALL_CUTOFF) -> date:
    """Start of the 30-day refit block containing ``day``."""
    offset = (day - cutoff).days
    block = max(0, offset // REFIT_DAYS)
    return cutoff + timedelta(days=REFIT_DAYS * block)


def refit_training_rows(all_rows: list[dict], block_start: date) -> list[dict]:
    """Rows usable for a refit at ``block_start``: only games before it.

    This is the no-leakage rule for the walk-forward variants — a refit
    never sees the game it is about to predict, or any later game.
    """
    return [m for m in all_rows if m["date"] < block_start]


def _fit(rows: list[dict]):
    return fit_goals([(m["date"], m["home"], m["away"], m["hg"], m["ag"]) for m in rows],
                     joint_mle=True)


def _score_one(model, match: dict, correction: float = 1.0) -> dict | None:
    """Score one test game with a fitted model. None when a team is unknown
    to the model (same skip rule as scripts/backtest.py)."""
    if not model.known(match["home"]) or not model.known(match["away"]):
        return None
    lam_h, lam_a = model.lambdas(match["home"], match["away"])
    if correction != 1.0:
        lam_h, lam_a = lam_h / correction, lam_a / correction
    matrix = goal_matrix(lam_h, lam_a, model.rho)
    probs = outcome_probs(matrix)
    top = top_scorelines(matrix, 5)
    actual = (match["hg"], match["ag"])
    return {"probs": probs, "y": _outcome(match["hg"], match["ag"]),
            "top1": (top[0][0], top[0][1]) == actual,
            "top3": any((h, a) == actual for h, a, _p in top[:3]),
            "top5": any((h, a) == actual for h, a, _p in top),
            "top1_score": f"{top[0][0]}-{top[0][1]}",
            "actual_score": f"{match['hg']}-{match['ag']}"}


def _pack(scored: list[dict]) -> dict | None:
    if not scored:
        return None
    probs = np.array([s["probs"] for s in scored])
    y = np.array([s["y"] for s in scored])
    n = len(scored)
    return {"n": n,
            "result_pct": round(100 * float(_accuracy(probs, y)), 2),
            "exact_top1_pct": round(100 * sum(1 for s in scored if s["top1"]) / n, 2),
            "exact_top3_pct": round(100 * sum(1 for s in scored if s["top3"]) / n, 2),
            "exact_top5_pct": round(100 * sum(1 for s in scored if s["top5"]) / n, 2),
            "log_loss": round(float(_log_loss(probs, y)), 4)}


def _classify_top1(predicted_score: str, actual_score: str) -> str:
    from app.accuracy import _classify_miss

    return _classify_miss(predicted_score, actual_score)


def run_variant_a(train: list[dict], test: list[dict]) -> list[dict]:
    model = _fit(train)
    return [s for s in (_score_one(model, m) for m in test) if s is not None]


def run_variant_b(train: list[dict], test: list[dict]) -> list[dict]:
    """Walk-forward expanding refit every 30 days."""
    all_rows = sorted(train + test, key=lambda m: m["date"])
    models: dict[date, object] = {}
    scored = []
    for match in sorted(test, key=lambda m: m["date"]):
        block = block_start_for(match["date"])
        if block not in models:
            models[block] = _fit(refit_training_rows(all_rows, block))
        scored_one = _score_one(models[block], match)
        if scored_one is not None:
            scored.append(scored_one)
    return scored


def run_variant_c(train: list[dict], test: list[dict]) -> list[dict]:
    """Walk-forward refit + total-goals correction learned from misses so far.

    The correction starts at 1.0 and is updated only AFTER a game is
    scored, from that game's own miss — so a game is never priced with
    knowledge of itself or of any later game.
    """
    all_rows = sorted(train + test, key=lambda m: m["date"])
    models: dict[date, object] = {}
    correction = 1.0
    scored = []
    for match in sorted(test, key=lambda m: m["date"]):
        block = block_start_for(match["date"])
        if block not in models:
            models[block] = _fit(refit_training_rows(all_rows, block))
        scored_one = _score_one(models[block], match, correction=correction)
        if scored_one is None:
            continue
        scored.append(scored_one)
        if not (scored_one["top1_score"] == scored_one["actual_score"]):
            reason = _classify_top1(scored_one["top1_score"], scored_one["actual_score"])
            correction = update_total_goals_correction(correction, reason)
    return scored, correction


def run() -> dict:
    rows = _read_football()
    by_comp: dict[str, list[dict]] = {code: [] for code in MAJOR}
    for row in rows:
        if row["competition"] in by_comp:
            by_comp[row["competition"]].append(row)
    report = {
        "generated": date.today().isoformat(),
        "protocol": ("Per league: train on matches before 2025-08-01, test 2025-08-01 to "
                     "2026-06-15, football-data.co.uk season zips 2122-2627. "
                     "A: one static pre-season fit. B: expanding refit every 30 days on "
                     "games finished before the block starts. C: B plus a per-league "
                     "total-goals correction (clamped 0.95-1.05) learned only from test "
                     "games already scored. xG blend and player/lineup levers are NOT "
                     "measured here — the CSVs carry no xG, scorers or lineups."),
        "target_exact_top1_pct": 20.0,
        "variants": {},
        "leagues": {},
    }
    pooled = {"A": [], "B": [], "C": []}
    final_corrections = {}
    for code in MAJOR:
        matches = sorted(by_comp[code], key=lambda m: m["date"])
        train, test = split_league(matches)
        if len(train) < 200 or len(test) < 40:
            continue
        scored_a = run_variant_a(train, test)
        scored_b = run_variant_b(train, test)
        scored_c, final_correction = run_variant_c(train, test)
        final_corrections[code] = final_correction
        for key, scored in (("A", scored_a), ("B", scored_b), ("C", scored_c)):
            pooled[key].extend(scored)
        from app.sports.football import LEAGUES

        report["leagues"][code] = {
            "name": LEAGUES.get(code, code),
            "A": _pack(scored_a), "B": _pack(scored_b), "C": _pack(scored_c),
            "final_correction_C": final_correction,
        }
        print(f"{code} {LEAGUES.get(code, code)}: A={_pack(scored_a)} B={_pack(scored_b)} "
              f"C={_pack(scored_c)} corr={final_correction}", flush=True)
    for key in ("A", "B", "C"):
        report["variants"][key] = _pack(pooled[key])
    report["final_corrections_C"] = final_corrections
    return report


def main() -> None:
    report = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
