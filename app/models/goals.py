"""Poisson goal models: Maher attack/defence with a Dixon-Coles low-score correction.

Dixon and Coles (1997) adjust the independent Poisson likelihood for the
dependence in 0-0, 1-0, 0-1 and 1-1. Time decay follows the same paper: each
match is weighted by exp(-xi * days before the most recent match). Rates are
initialised by Maher's (1982) multiplicative model, then jointly refined by
maximum likelihood when the league is small enough for that to be quick.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np
from scipy.optimize import minimize
from scipy.special import gammaln
from scipy.stats import poisson

HALF_LIFE_DAYS = 140.0


def time_weights(dates: list[date], half_life_days: float = HALF_LIFE_DAYS) -> np.ndarray:
    if not dates:
        return np.zeros(0)
    xi = math.log(2.0) / half_life_days
    latest = max(dates)
    days = np.array([(latest - d).days for d in dates], dtype=float)
    return np.exp(-xi * days)


@dataclass
class GoalModel:
    attack: dict[str, float]
    defense: dict[str, float]
    mu: float
    home_adv: float
    rho: float
    method: str
    n_matches: int

    def known(self, team: str) -> bool:
        return team in self.attack

    def lambdas(self, home: str, away: str) -> tuple[float, float]:
        ah = self.attack.get(home, 0.0)
        dh = self.defense.get(home, 0.0)
        aa = self.attack.get(away, 0.0)
        da = self.defense.get(away, 0.0)
        lam_h = math.exp(_clip(self.mu + self.home_adv + ah + da))
        lam_a = math.exp(_clip(self.mu + aa + dh))
        return lam_h, lam_a

    def to_dict(self) -> dict:
        return {
            "attack": self.attack,
            "defense": self.defense,
            "mu": self.mu,
            "home_adv": self.home_adv,
            "rho": self.rho,
            "method": self.method,
            "n_matches": self.n_matches,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "GoalModel":
        return cls(
            attack={k: float(v) for k, v in raw["attack"].items()},
            defense={k: float(v) for k, v in raw["defense"].items()},
            mu=float(raw["mu"]),
            home_adv=float(raw["home_adv"]),
            rho=float(raw["rho"]),
            method=str(raw["method"]),
            n_matches=int(raw["n_matches"]),
        )


def _clip(value: float) -> float:
    return float(np.clip(value, -2.6, 2.3))


def _geo_center(values: dict[str, float]) -> dict[str, float]:
    keys = list(values)
    logs = np.log(np.clip([values[k] for k in keys], 1e-4, 1e4))
    logs = logs - logs.mean()
    return {k: float(math.exp(v)) for k, v in zip(keys, logs)}


def fit_maher(
    teams: list[str],
    home_idx: np.ndarray,
    away_idx: np.ndarray,
    hg: np.ndarray,
    ag: np.ndarray,
    weights: np.ndarray,
    *,
    iterations: int = 30,
    prior: float = 8.0,
) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Multiplicative Maher iteration. Returns log attack, log defence, mu, home."""
    n = len(teams)
    att = np.ones(n)
    deff = np.ones(n)
    base = max(0.35, float(np.average(ag, weights=weights)))
    home_m = max(0.85, float(np.average(hg, weights=weights) / base))
    for _ in range(iterations):
        new_att = np.zeros(n)
        for i in range(n):
            num = prior
            den = prior
            as_home = home_idx == i
            as_away = away_idx == i
            if np.any(as_home):
                num += float((weights[as_home] * hg[as_home]).sum())
                den += float((weights[as_home] * base * home_m * deff[away_idx[as_home]]).sum())
            if np.any(as_away):
                num += float((weights[as_away] * ag[as_away]).sum())
                den += float((weights[as_away] * base * deff[home_idx[as_away]]).sum())
            new_att[i] = num / max(den, 1e-6)
        att = np.exp(np.log(np.clip(new_att, 1e-3, 20)) - np.mean(np.log(np.clip(new_att, 1e-3, 20))))
        new_def = np.zeros(n)
        for i in range(n):
            num = prior
            den = prior
            as_home = home_idx == i
            as_away = away_idx == i
            if np.any(as_home):
                num += float((weights[as_home] * ag[as_home]).sum())
                den += float((weights[as_home] * base * att[away_idx[as_home]]).sum())
            if np.any(as_away):
                num += float((weights[as_away] * hg[as_away]).sum())
                den += float((weights[as_away] * base * home_m * att[home_idx[as_away]]).sum())
            new_def[i] = num / max(den, 1e-6)
        deff = np.exp(np.log(np.clip(new_def, 1e-3, 20)) - np.mean(np.log(np.clip(new_def, 1e-3, 20))))
        away_factor = att[away_idx] * deff[home_idx]
        home_factor = home_m * att[home_idx] * deff[away_idx]
        base = max(0.25, float((weights * ag).sum() / max((weights * away_factor).sum(), 1e-6)))
        home_m = max(0.8, float((weights * hg).sum() / max((weights * base * (att[home_idx] * deff[away_idx])).sum(), 1e-6)))
    return np.log(att), np.log(deff), math.log(base), math.log(home_m)


def _tau(hg: np.ndarray, ag: np.ndarray, lam_h: np.ndarray, lam_a: np.ndarray, rho: float) -> np.ndarray:
    tau = np.ones(len(hg))
    m00 = (hg == 0) & (ag == 0)
    m10 = (hg == 1) & (ag == 0)
    m01 = (hg == 0) & (ag == 1)
    m11 = (hg == 1) & (ag == 1)
    tau[m00] = 1.0 - lam_h[m00] * lam_a[m00] * rho
    tau[m10] = 1.0 + lam_a[m10] * rho
    tau[m01] = 1.0 + lam_h[m01] * rho
    tau[m11] = 1.0 - rho
    return tau


def _rho_grid(
    lam_h: np.ndarray,
    lam_a: np.ndarray,
    hg: np.ndarray,
    ag: np.ndarray,
    weights: np.ndarray,
) -> float:
    base = hg * np.log(lam_h) - lam_h - gammaln(hg + 1) + ag * np.log(lam_a) - lam_a - gammaln(ag + 1)
    best_rho = 0.0
    best = float("inf")
    for rho in np.linspace(-0.2, 0.1, 31):
        tau = _tau(hg, ag, lam_h, lam_a, float(rho))
        if np.any(tau <= 1e-4):
            continue
        nll = float(-(weights * (base + np.log(tau))).sum())
        if nll < best:
            best = nll
            best_rho = float(rho)
    return best_rho


def _fit_mle(
    att0: np.ndarray,
    def0: np.ndarray,
    mu0: float,
    home0: float,
    rho0: float,
    home_idx: np.ndarray,
    away_idx: np.ndarray,
    hg: np.ndarray,
    ag: np.ndarray,
    weights: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float, float, float] | None:
    n = len(att0)
    # Free attack/defence for every team except the last, which is minus the sum.
    active = n
    if active < 2:
        return None

    def unpack(theta: np.ndarray) -> tuple[np.ndarray, np.ndarray, float, float, float]:
        att = np.zeros(active)
        deff = np.zeros(active)
        att[:-1] = theta[: active - 1]
        att[-1] = -att[:-1].sum()
        deff[:-1] = theta[active - 1 : 2 * (active - 1)]
        deff[-1] = -deff[:-1].sum()
        mu, home, rho = theta[-3:]
        return att, deff, float(mu), float(home), float(rho)

    def nll(theta: np.ndarray) -> float:
        att, deff, mu, home, rho = unpack(theta)
        lin_h = mu + home + att[home_idx] + deff[away_idx]
        lin_a = mu + att[away_idx] + deff[home_idx]
        lam_h = np.exp(np.clip(lin_h, -2.6, 2.3))
        lam_a = np.exp(np.clip(lin_a, -2.6, 2.3))
        tau = _tau(hg, ag, lam_h, lam_a, rho)
        if np.any(tau <= 1e-4) or not np.isfinite(tau).all():
            return 1e9
        ll = hg * np.log(lam_h) - lam_h - gammaln(hg + 1)
        ll = ll + ag * np.log(lam_a) - lam_a - gammaln(ag + 1) + np.log(tau)
        penalty = 0.4 * float(np.sum(att**2) + np.sum(deff**2))
        value = float(-(weights * ll).sum() + penalty)
        if not math.isfinite(value):
            return 1e9
        return value

    theta0 = np.concatenate([att0[:-1], def0[:-1], np.array([mu0, home0, rho0])])
    bounds = [(-2.2, 2.2)] * (2 * (active - 1)) + [(-0.4, 1.4), (-0.15, 0.8), (-0.2, 0.12)]
    result = minimize(nll, theta0, method="L-BFGS-B", bounds=bounds, options={"maxiter": 80, "ftol": 1e-6})
    if not result.success and result.fun >= nll(theta0) - 1e-3:
        return None
    return unpack(result.x)


def fit_goals(
    rows: list[tuple[date, str, str, int, int]],
    *,
    half_life_days: float = HALF_LIFE_DAYS,
    min_team_matches: int = 8,
    joint_mle: bool = True,
) -> GoalModel:
    if len(rows) < 20:
        raise ValueError("not enough matches to fit a goal model")
    counts: dict[str, int] = {}
    for _, home, away, _, _ in rows:
        counts[home] = counts.get(home, 0) + 1
        counts[away] = counts.get(away, 0) + 1
    teams = sorted(t for t, n in counts.items() if n >= min_team_matches)
    if len(teams) < 4:
        teams = sorted(counts)
    index = {team: i for i, team in enumerate(teams)}
    kept = [r for r in rows if r[1] in index and r[2] in index]
    dates = [r[0] for r in kept]
    weights = time_weights(dates, half_life_days)
    home_idx = np.array([index[r[1]] for r in kept])
    away_idx = np.array([index[r[2]] for r in kept])
    hg = np.array([r[3] for r in kept], dtype=float)
    ag = np.array([r[4] for r in kept], dtype=float)
    att, deff, mu, home, = fit_maher(teams, home_idx, away_idx, hg, ag, weights)
    lam_h = np.exp(np.clip(mu + home + att[home_idx] + deff[away_idx], -2.6, 2.3))
    lam_a = np.exp(np.clip(mu + att[away_idx] + deff[home_idx], -2.6, 2.3))
    rho = _rho_grid(lam_h, lam_a, hg, ag, weights)
    method = "maher+dixon-coles-rho"
    if joint_mle and len(teams) <= 36:
        refined = _fit_mle(att, deff, mu, home, rho, home_idx, away_idx, hg, ag, weights)
        if refined is not None:
            att, deff, mu, home, rho = refined
            method = "dixon-coles"
    attack = {team: float(att[i]) for i, team in enumerate(teams)}
    defense = {team: float(deff[i]) for i, team in enumerate(teams)}
    return GoalModel(
        attack=attack,
        defense=defense,
        mu=float(mu),
        home_adv=float(home),
        rho=float(rho),
        method=method,
        n_matches=len(kept),
    )


def goal_matrix(lam_h: float, lam_a: float, rho: float, max_goals: int = 10) -> np.ndarray:
    goals = np.arange(0, max_goals + 1)
    ph = poisson.pmf(goals, lam_h)
    pa = poisson.pmf(goals, lam_a)
    mat = np.outer(ph, pa)
    tau = np.ones_like(mat)
    tau[0, 0] = 1.0 - lam_h * lam_a * rho
    if max_goals >= 1:
        tau[1, 0] = 1.0 + lam_a * rho
        tau[0, 1] = 1.0 + lam_h * rho
        tau[1, 1] = 1.0 - rho
    tau = np.maximum(tau, 1e-8)
    mat = mat * tau
    total = float(mat.sum())
    if total <= 0 or not math.isfinite(total):
        mat = np.outer(ph, pa)
        total = float(mat.sum())
    return mat / total


def outcome_probs(mat: np.ndarray) -> tuple[float, float, float]:
    idx = np.arange(mat.shape[0])
    home = idx[:, None] > idx[None, :]
    draw = idx[:, None] == idx[None, :]
    away = idx[:, None] < idx[None, :]
    return float(mat[home].sum()), float(mat[draw].sum()), float(mat[away].sum())


def blend_market(mat: np.ndarray, market: tuple[float, float, float], weight: float) -> np.ndarray:
    if weight <= 0:
        return mat
    model = np.array(outcome_probs(mat), dtype=float)
    model = model / model.sum()
    target = (1.0 - weight) * model + weight * np.asarray(market, dtype=float)
    target = np.clip(target, 1e-8, None)
    target = target / target.sum()
    out = mat.copy()
    idx = np.arange(out.shape[0])
    masks = (
        idx[:, None] > idx[None, :],
        idx[:, None] == idx[None, :],
        idx[:, None] < idx[None, :],
    )
    for mask, share in zip(masks, target):
        current = float(out[mask].sum())
        if current <= 1e-12:
            continue
        out[mask] *= share / current
    return out / out.sum()


def remove_ties(mat: np.ndarray) -> np.ndarray:
    out = mat.copy()
    np.fill_diagonal(out, 0.0)
    total = float(out.sum())
    if total <= 0:
        return mat
    return out / total


def expected_goals(mat: np.ndarray) -> tuple[float, float]:
    goals = np.arange(mat.shape[0], dtype=float)
    return float((mat.sum(axis=1) * goals).sum()), float((mat.sum(axis=0) * goals).sum())


def top_scorelines(mat: np.ndarray, k: int = 6) -> list[tuple[int, int, float]]:
    flat = [(float(mat[i, j]), i, j) for i in range(mat.shape[0]) for j in range(mat.shape[1])]
    flat.sort(reverse=True)
    return [(i, j, p) for p, i, j in flat[:k]]


def over_under(mat: np.ndarray, line: float) -> tuple[float, float]:
    over = 0.0
    for i in range(mat.shape[0]):
        for j in range(mat.shape[1]):
            if i + j > line:
                over += float(mat[i, j])
    over = min(1.0, max(0.0, over))
    return over, 1.0 - over


def both_teams_score(mat: np.ndarray) -> tuple[float, float]:
    yes = 1.0 - float(mat[0, :].sum()) - float(mat[:, 0].sum()) + float(mat[0, 0])
    yes = min(1.0, max(0.0, yes))
    return yes, 1.0 - yes
