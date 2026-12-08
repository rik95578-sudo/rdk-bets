"""Football training with match-context factors, feature-group selection and extra markets.

Called by train_models.py. Selection protocol (overfitting guard):
  * rolling-origin validation: three seasons before the holdout (from 2022-07-01,
    2023-07-01, 2024-07-01), each trained only on earlier data;
  * a context group is kept only if adding it lowers the mean validation log loss
    of the 1X2 model and does not raise it in two of the three folds;
  * the holdout season (from 2025-07-01) is never used for selection; it reports
    before (base features) vs after (base + kept groups), with a paired bootstrap
    p-value and Holm correction across the groups that were tested.
"""

from __future__ import annotations

import csv
import gzip
import io
import math
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

from app.rdk_ai.context import GROUPS, SETPIECE_FEATURES, FootballContext, load_tables

FOLDS = [(date(2022, 7, 1), date(2023, 7, 1)), (date(2023, 7, 1), date(2024, 7, 1)), (date(2024, 7, 1), date(2025, 7, 1))]


def load_weather(games: list[dict], stadiums: dict, raw: Path) -> int:
    need = defaultdict(set)
    for g in games:
        st = stadiums.get(g["home"], {}).get("station")
        if st:
            need[st].add(g["date"].isoformat())
    table = {}
    for sid, days in need.items():
        path = raw / "meteostat" / "daily" / f"{sid}.csv.gz"
        if not path.exists():
            continue
        try:
            text = gzip.decompress(path.read_bytes()).decode()
        except OSError:
            continue
        for row in csv.reader(io.StringIO(text)):
            if row and row[0] in days:
                def num(i):
                    try:
                        return float(row[i]) if row[i] != "" else None
                    except (ValueError, IndexError):
                        return None
                # date,tavg,tmin,tmax,prcp,snow,wdir,wspd,...
                table[(sid, row[0])] = (num(4), num(7), num(3), num(2))
    hit = 0
    for g in games:
        st = stadiums.get(g["home"], {}).get("station")
        wx = table.get((st, g["date"].isoformat())) if st else None
        if wx:
            g["wx"] = wx
            hit += 1
    return hit


def context_rows(games: list[dict], raw: Path, espn_rows: list[dict]) -> tuple[list[dict], dict]:
    tables = load_tables()
    ctx = FootballContext(tables)
    keys = {(g["date"], g["home"]) for g in games} | {(g["date"], g["away"]) for g in games}
    ctx.add_espn(espn_rows, keys)
    ctx.sort_late()
    wx = load_weather(games, tables["stadiums"], raw)
    feats = []
    for g in games:
        feats.append(ctx.features(g))
        ctx.update(g)
    cover = {grp: float(np.mean([any(not math.isnan(f[n]) for n in names) for f in feats])) for grp, names in GROUPS.items()}
    return feats, {"weather_rows": wx, "coverage": {k: round(v, 3) for k, v in cover.items()},
                   "stadiums": len(tables["stadiums"]), "managers": len(tables["managers"]), "espn_teams": len(tables["espn_names"])}


def fast_model(classes: int):
    return HistGradientBoostingClassifier(max_iter=200, learning_rate=0.06, max_leaf_nodes=24, min_samples_leaf=80,
                                          l2_regularization=1.0, early_stopping=True, validation_fraction=0.1, random_state=7)


def logloss(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-6, 1)
    p = p / p.sum(axis=1, keepdims=True)
    return -np.log(p[np.arange(len(y)), y])


def select_groups(Xb: np.ndarray, ctx: dict[str, np.ndarray], y: np.ndarray, dates: np.ndarray, log=print) -> dict:
    results = {"folds": [], "groups": {}}
    base_ll = []
    for start, end in FOLDS:
        tr, va = dates < start, (dates >= start) & (dates < end)
        m = fast_model(3).fit(Xb[tr], y[tr])
        base_ll.append(float(logloss(m.predict_proba(Xb[va]), y[va]).mean()))
    results["base_val_ll"] = [round(v, 5) for v in base_ll]
    kept = []
    for grp, M in ctx.items():
        lls = []
        for (start, end), b in zip(FOLDS, base_ll):
            tr, va = dates < start, (dates >= start) & (dates < end)
            X = np.hstack([Xb, M])
            m = fast_model(3).fit(X[tr], y[tr])
            lls.append(float(logloss(m.predict_proba(X[va]), y[va]).mean()))
        deltas = [a - b for a, b in zip(lls, base_ll)]
        ok = float(np.mean(deltas)) < 0 and sum(d > 0 for d in deltas) <= 1
        results["groups"][grp] = {"val_ll_delta": [round(d, 5) for d in deltas], "mean_delta": round(float(np.mean(deltas)), 5), "kept": ok}
        log(f"  group {grp}: mean delta {np.mean(deltas):+.5f} {'KEEP' if ok else 'drop'}")
        if ok:
            kept.append(grp)
    results["kept"] = kept
    return results


def paired_bootstrap(a: np.ndarray, b: np.ndarray, n: int = 2000, seed: int = 5) -> float:
    """One-sided p-value that model b (after) is not better than a (before) on per-row log loss."""
    rng = np.random.default_rng(seed)
    d = a - b
    idx = rng.integers(0, len(d), size=(n, len(d)))
    means = d[idx].mean(axis=1)
    return float(np.mean(means <= 0))


def holm(pvals: dict[str, float]) -> dict[str, float]:
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    out, running = {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = round(running, 4)
    return out


def drawdown(profits: list[float]) -> dict:
    if not profits:
        return {"bets": 0}
    eq = np.cumsum(profits)
    peak = np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:]
    dd = float((peak - eq).max())
    streak = worst = 0
    for p in profits:
        streak = streak + 1 if p < 0 else 0
        worst = max(worst, streak)
    # Stress test: reshuffle the same bets 2,000 times for the range of drawdowns luck alone gives.
    rng = np.random.default_rng(3)
    arr = np.array(profits)
    sims = []
    for _ in range(2000):
        e = np.cumsum(rng.permutation(arr))
        sims.append(float((np.maximum.accumulate(np.concatenate([[0.0], e]))[1:] - e).max()))
    return {"bets": len(profits), "profit_units": round(float(eq[-1]), 2), "roi": round(float(eq[-1]) / len(profits), 4),
            "max_drawdown_units": round(dd, 2), "longest_losing_run": worst,
            "stress_drawdown_p95_units": round(float(np.percentile(sims, 95)), 2),
            "stress_drawdown_worst_units": round(float(np.max(sims)), 2)}


def roi_by_month(rows: list[dict], profits: list[float]) -> list[dict]:
    by = defaultdict(lambda: [0, 0.0])
    for r, p in zip(rows, profits):
        k = r["date"].strftime("%Y-%m")
        by[k][0] += 1
        by[k][1] += p
    return [{"month": k, "bets": n, "roi": round(s / n, 4)} for k, (n, s) in sorted(by.items())]


def poisson_over(lam: np.ndarray, line: float) -> np.ndarray:
    k = int(math.floor(line))
    cdf = np.zeros_like(lam)
    term = np.exp(-lam)
    for i in range(k + 1):
        if i > 0:
            term = term * lam / i
        cdf = cdf + term
    return 1 - cdf
