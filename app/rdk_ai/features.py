"""Walk-forward team features shared by training (scripts/train_models.py) and the live app.

Every feature for a game is computed only from games played before it, so the
same code can replay history for training and then describe tomorrow's fixture.
Features do not depend on team names, which lets the live app use its own data
sources while the models were trained on longer archives.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from datetime import date

SPORT_CONFIG = {
    # k factor, home advantage in Elo points, form window, draws possible
    "football": {"k": 20.0, "home_adv": 60.0, "window": 6, "draws": True},
    "basketball": {"k": 20.0, "home_adv": 70.0, "window": 10, "draws": False},
    "american_football": {"k": 24.0, "home_adv": 48.0, "window": 6, "draws": False},
    "ice_hockey": {"k": 8.0, "home_adv": 30.0, "window": 10, "draws": False},
    "baseball": {"k": 5.0, "home_adv": 20.0, "window": 10, "draws": False},
    "tennis": {"k": 26.0, "home_adv": 0.0, "window": 10, "draws": False},
}

FOOTBALL_FEATURES = [
    "elo_diff", "home", "form_h", "form_a", "gf_h", "ga_h", "gf_a", "ga_a",
    "sot_f_h", "sot_a_h", "sot_f_a", "sot_a_a", "rest_h", "rest_a", "n_h", "n_a",
    "imp_h", "imp_d", "imp_a", "imp_over25", "league_goals", "league_draws",
]
GENERIC_FEATURES = [
    "elo_diff", "home", "form_h", "form_a", "pf_h", "pa_h", "pf_a", "pa_a",
    "rest_h", "rest_a", "n_h", "n_a", "imp_h",
]

NAN = float("nan")


def _mean(values) -> float:
    return sum(values) / len(values) if values else NAN


def devig(prices) -> list[float] | None:
    try:
        inv = [1.0 / float(p) for p in prices]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if any(not math.isfinite(x) or x <= 0 for x in inv):
        return None
    total = sum(inv)
    return [x / total for x in inv]


class TeamState:
    """Running Elo, form, scoring and rest for every team in one sport."""

    def __init__(self, sport: str) -> None:
        cfg = SPORT_CONFIG[sport]
        self.sport = sport
        self.k = cfg["k"]
        self.home_adv = cfg["home_adv"]
        self.window = cfg["window"]
        self.draws = cfg["draws"]
        self.elo: dict[str, float] = defaultdict(lambda: 1500.0)
        self.last: dict[str, date] = {}
        self.results: dict[str, deque] = defaultdict(lambda: deque(maxlen=self.window))
        self.scored: dict[str, deque] = defaultdict(lambda: deque(maxlen=self.window))
        self.conceded: dict[str, deque] = defaultdict(lambda: deque(maxlen=self.window))
        self.sot_for: dict[str, deque] = defaultdict(lambda: deque(maxlen=self.window))
        self.sot_against: dict[str, deque] = defaultdict(lambda: deque(maxlen=self.window))
        self.games: dict[str, int] = defaultdict(int)
        self.league_goals: dict[str, deque] = defaultdict(lambda: deque(maxlen=300))
        self.league_draws: dict[str, deque] = defaultdict(lambda: deque(maxlen=300))

    def _rating(self, team: str, when: date) -> float:
        rating = self.elo[team]
        last = self.last.get(team)
        if last is not None and (when - last).days > 75:
            # Off-season: pull a quarter of the way back to the mean.
            rating = 1500.0 + 0.75 * (rating - 1500.0)
            self.elo[team] = rating
        return rating

    def _rest(self, team: str, when: date) -> float:
        last = self.last.get(team)
        if last is None:
            return NAN
        return float(min(max((when - last).days, 0), 21))

    def elo_prob(self, home: str, away: str, when: date, neutral: bool = False) -> float:
        diff = self._rating(home, when) - self._rating(away, when) + (0.0 if neutral else self.home_adv)
        return 1.0 / (1.0 + 10 ** (-diff / 400.0))

    def features(self, home: str, away: str, when: date, *, neutral: bool = False,
                 odds=None, over_odds=None, league: str = "") -> list[float]:
        diff = self._rating(home, when) - self._rating(away, when) + (0.0 if neutral else self.home_adv)
        common_h = [_mean(self.results[home]), _mean(self.results[away])]
        if self.sport == "football":
            implied = devig(odds) if odds else None
            over = devig(over_odds) if over_odds else None
            return [
                diff, 0.0 if neutral else 1.0, *common_h,
                _mean(self.scored[home]), _mean(self.conceded[home]),
                _mean(self.scored[away]), _mean(self.conceded[away]),
                _mean(self.sot_for[home]), _mean(self.sot_against[home]),
                _mean(self.sot_for[away]), _mean(self.sot_against[away]),
                self._rest(home, when), self._rest(away, when),
                float(min(self.games[home], 30)), float(min(self.games[away], 30)),
                *(implied if implied else [NAN, NAN, NAN]),
                over[0] if over else NAN,
                _mean(self.league_goals[league]), _mean(self.league_draws[league]),
            ]
        implied = devig(odds) if odds else None
        return [
            diff, 0.0 if neutral else 1.0, *common_h,
            _mean(self.scored[home]), _mean(self.conceded[home]),
            _mean(self.scored[away]), _mean(self.conceded[away]),
            self._rest(home, when), self._rest(away, when),
            float(min(self.games[home], 30)), float(min(self.games[away], 30)),
            implied[0] if implied else NAN,
        ]

    def update(self, home: str, away: str, when: date, hs: float, as_: float, *,
               neutral: bool = False, hst=None, ast=None, league: str = "") -> None:
        expected = self.elo_prob(home, away, when, neutral)
        if hs > as_:
            actual, rh, ra = 1.0, 1.0, 0.0
        elif hs < as_:
            actual, rh, ra = 0.0, 0.0, 1.0
        else:
            actual, rh, ra = 0.5, 0.5, 0.5
        margin = abs(hs - as_)
        mult = math.log(margin + 1.0) + 1.0 if self.sport in {"football", "ice_hockey", "american_football", "basketball"} else 1.0
        if self.sport == "basketball":
            mult = math.log(margin + 1.0) / 2.0 + 0.6
        change = self.k * mult * (actual - expected)
        self.elo[home] += change
        self.elo[away] -= change
        if self.sport == "football":
            # Points per game on a 0..1 scale (win 1, draw 1/3) is a sharper form signal.
            rh = {1.0: 1.0, 0.5: 1 / 3, 0.0: 0.0}[rh]
            ra = {1.0: 1.0, 0.5: 1 / 3, 0.0: 0.0}[ra]
        self.results[home].append(rh)
        self.results[away].append(ra)
        self.scored[home].append(hs)
        self.conceded[home].append(as_)
        self.scored[away].append(as_)
        self.conceded[away].append(hs)
        if hst is not None and ast is not None:
            self.sot_for[home].append(hst)
            self.sot_against[home].append(ast)
            self.sot_for[away].append(ast)
            self.sot_against[away].append(hst)
        self.games[home] += 1
        self.games[away] += 1
        self.last[home] = when
        self.last[away] = when
        if league:
            self.league_goals[league].append(hs + as_)
            self.league_draws[league].append(1.0 if hs == as_ else 0.0)
