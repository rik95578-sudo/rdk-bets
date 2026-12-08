"""Elo ratings with an optional margin-of-victory multiplier.

The logistic win probability uses the classical 400-point scale. The margin
multiplier follows the FiveThirtyEight form: upsets move the rating more than
expected blowouts. Home advantage is a constant added to the home rating and
can be calibrated so that average predicted home win probability matches history.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field


def win_probability(rating_a: float, rating_b: float) -> float:
    return 1.0 / (1.0 + 10 ** (-(rating_a - rating_b) / 400.0))


def mov_multiplier(margin: float, winner_elo: float, loser_elo: float) -> float:
    return math.log(abs(margin) + 1.0) * (2.2 / (2.2 + 0.001 * (winner_elo - loser_elo)))


@dataclass
class EloTable:
    k: float = 20.0
    home_adv: float = 0.0
    initial: float = 1500.0
    use_mov: bool = False
    ratings: dict[str, float] = field(default_factory=dict)
    played: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    recent: dict[str, deque] = field(default_factory=lambda: defaultdict(lambda: deque(maxlen=8)))

    def get(self, name: str) -> float:
        return self.ratings.get(name, self.initial)

    def expect(self, home: str, away: str, neutral: bool = False) -> float:
        adv = 0.0 if neutral else self.home_adv
        return win_probability(self.get(home) + adv, self.get(away))

    def update(
        self,
        home: str,
        away: str,
        home_score: float,
        away_score: float,
        *,
        neutral: bool = False,
        when: str | None = None,
    ) -> None:
        adv = 0.0 if neutral else self.home_adv
        rh = self.get(home)
        ra = self.get(away)
        expected = win_probability(rh + adv, ra)
        if home_score > away_score:
            actual_h, actual_a = 1.0, 0.0
            mult = mov_multiplier(home_score - away_score, rh + adv, ra) if self.use_mov else 1.0
        elif home_score < away_score:
            actual_h, actual_a = 0.0, 1.0
            mult = mov_multiplier(away_score - home_score, ra, rh + adv) if self.use_mov else 1.0
        else:
            actual_h, actual_a = 0.5, 0.5
            mult = 1.0
        step = self.k * mult
        self.ratings[home] = rh + step * (actual_h - expected)
        self.ratings[away] = ra + step * (actual_a - (1.0 - expected))
        self.played[home] += 1
        self.played[away] += 1
        marker_h = "W" if home_score > away_score else "L" if home_score < away_score else "D"
        marker_a = "W" if away_score > home_score else "L" if away_score < home_score else "D"
        self.recent[home].append((when, marker_h, home_score, away_score, away, True))
        self.recent[away].append((when, marker_a, away_score, home_score, home, False))

    def form(self, name: str) -> str:
        rows = list(self.recent.get(name, []))
        if not rows:
            return "No recent matches in the sample."
        # Most recent last, which reads left-to-right as a run of results.
        letters = " ".join(item[1] for item in rows[-5:])
        detail = ", ".join(
            f"{'H' if item[5] else 'A'} {int(item[2])}-{int(item[3])} vs {item[4]}" for item in rows[-5:]
        )
        return f"{letters} (most recent last). {detail}."


def calibrate_home_advantage(
    games: list[tuple[str, str, float, float, bool]],
    *,
    k: float,
    use_mov: bool,
    lo: float = 0.0,
    hi: float = 140.0,
) -> float:
    """Binary search the home edge so predicted and observed home win rates agree.

    Draws count as half a win for both the prediction target and the result.
    `games` must already be in chronological order. The flag is neutral-site.
    """
    if len(games) < 30:
        return 0.0

    def predicted(hfa: float) -> float:
        table = EloTable(k=k, home_adv=hfa, use_mov=use_mov)
        total = 0.0
        weight = 0.0
        for home, away, hs, as_, neutral in games:
            if neutral:
                table.update(home, away, hs, as_, neutral=True)
                continue
            total += table.expect(home, away)
            weight += 1.0
            table.update(home, away, hs, as_)
        return total / weight if weight else 0.5

    observed_num = 0.0
    observed_den = 0.0
    for _, _, hs, as_, neutral in games:
        if neutral:
            continue
        observed_den += 1
        if hs > as_:
            observed_num += 1
        elif hs == as_:
            observed_num += 0.5
    if observed_den == 0:
        return 0.0
    target = observed_num / observed_den
    for _ in range(14):
        mid = (lo + hi) / 2
        if predicted(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2
