"""Elo win probability plus a normal model for margin and total points."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
from scipy.stats import norm

from app.models.elo import EloTable, calibrate_home_advantage, win_probability


class PointsModel:
    def __init__(self) -> None:
        self.elo = EloTable()
        self.off: dict[str, float] = {}
        self.defense: dict[str, float] = {}
        self.sigma_margin = 12.0
        self.sigma_total = 14.0
        self.tie_rate = 0.0
        self.league_points = 100.0
        self.home_adv = 0.0

    def fit(self, games: list, *, k: float, use_mov: bool, tie_rate: float | None = None) -> None:
        played = [g for g in games if g.hs is not None and g.as_ is not None]
        played.sort(key=lambda g: (g.date, g.event_id))
        if len(played) < 20:
            raise ValueError("not enough games to fit a points model")
        rows = [(g.home_key, g.away_key, float(g.hs), float(g.as_), bool(g.neutral)) for g in played]
        hfa = calibrate_home_advantage(rows, k=k, use_mov=use_mov)
        elo = EloTable(k=k, home_adv=hfa, use_mov=use_mov)
        avg = float(np.mean([g.hs for g in played] + [g.as_ for g in played]))
        off: dict[str, float] = defaultdict(lambda: avg)
        defense: dict[str, float] = defaultdict(lambda: avg)
        alpha = 0.05
        diffs: list[float] = []
        margins: list[float] = []
        total_err: list[float] = []
        ties = 0
        for game in played:
            if game.hs == game.as_:
                ties += 1
            diff = elo.get(game.home_key) + (0.0 if game.neutral else hfa) - elo.get(game.away_key)
            diffs.append(diff)
            margins.append(float(game.hs) - float(game.as_))
            pred_total = (off[game.home_key] * defense[game.away_key] + off[game.away_key] * defense[game.home_key]) / avg
            total_err.append(float(game.hs) + float(game.as_) - pred_total)
            off[game.home_key] = (1 - alpha) * off[game.home_key] + alpha * float(game.hs)
            off[game.away_key] = (1 - alpha) * off[game.away_key] + alpha * float(game.as_)
            defense[game.home_key] = (1 - alpha) * defense[game.home_key] + alpha * float(game.as_)
            defense[game.away_key] = (1 - alpha) * defense[game.away_key] + alpha * float(game.hs)
            elo.update(
                game.home_key,
                game.away_key,
                float(game.hs),
                float(game.as_),
                neutral=bool(game.neutral),
                when=game.date,
            )
        diff_a = np.asarray(diffs, dtype=float)
        margin_a = np.asarray(margins, dtype=float)
        variance = float(np.var(diff_a, ddof=1)) if len(diff_a) > 2 else 1.0
        if variance > 1:
            slope = float(np.cov(diff_a, margin_a, ddof=1)[0, 1] / variance)
            resid = margin_a - slope * diff_a
            sigma_m = float(np.std(resid, ddof=1))
        else:
            sigma_m = float(np.std(margin_a, ddof=1))
        sigma_t = float(np.std(total_err, ddof=1)) if len(total_err) > 5 else 12.0
        self.elo = elo
        self.off = dict(off)
        self.defense = dict(defense)
        self.sigma_margin = float(np.clip(sigma_m, 6.0, 28.0))
        self.sigma_total = float(np.clip(sigma_t, 6.0, 28.0))
        self.tie_rate = (ties / len(played)) if tie_rate is None else tie_rate
        self.league_points = avg
        self.home_adv = hfa

    def win_probability(self, home: str, away: str, *, neutral: bool = False) -> float:
        return self.elo.expect(home, away, neutral=neutral)

    def expected_points(
        self,
        home: str,
        away: str,
        *,
        win_prob: float | None = None,
        total_line: float | None = None,
        market_weight: float = 0.45,
    ) -> tuple[float, float, float]:
        p = self.win_probability(home, away) if win_prob is None else win_prob
        p = min(0.97, max(0.03, p))
        margin = float(norm.ppf(p)) * self.sigma_margin
        avg = self.league_points or 1.0
        total = (
            self.off.get(home, avg) * self.defense.get(away, avg)
            + self.off.get(away, avg) * self.defense.get(home, avg)
        ) / avg
        if total_line and total_line > 20:
            total = (1 - market_weight) * total + market_weight * total_line
        home_pts = max(0.5, (total + margin) / 2)
        away_pts = max(0.5, (total - margin) / 2)
        return home_pts, away_pts, home_pts + away_pts


def top_scores(
    home_mean: float,
    away_mean: float,
    sigma_margin: float,
    sigma_total: float,
    *,
    k: int = 5,
    allow_ties: bool = False,
) -> list[tuple[int, int, float]]:
    mean_m = home_mean - away_mean
    mean_t = home_mean + away_mean
    span_h = range(max(0, int(round(home_mean)) - 10), int(round(home_mean)) + 11)
    span_a = range(max(0, int(round(away_mean)) - 10), int(round(away_mean)) + 11)
    cells: list[tuple[float, int, int]] = []
    for home in span_h:
        for away in span_a:
            if not allow_ties and home == away:
                continue
            density = norm.pdf(home - away, mean_m, sigma_margin) * norm.pdf(home + away, mean_t, sigma_total) * 2
            cells.append((float(density), home, away))
    cells.sort(reverse=True)
    return [(h, a, p) for p, h, a in cells[:k]]


def over_prob(total_mean: float, sigma_total: float, line: float) -> float:
    return float(1 - norm.cdf(line, total_mean, sigma_total))


def blend_win_prob(model_prob: float, home_ml: float, away_ml: float, weight: float) -> float:
    from app.models.metrics import american_implied

    home = american_implied(home_ml)
    away = american_implied(away_ml)
    total = home + away
    if total <= 0:
        return model_prob
    market = home / total
    return (1 - weight) * model_prob + weight * market
