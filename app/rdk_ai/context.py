"""Match-context factors for football, shared by training and the live app.

Walk-forward like features.py: a game's factors use only what was known before
kick-off. Groups (each can be switched off if it does not help out of sample):

  travel      distance between grounds, time-zone gap, altitude
  weather     rain, wind, heat, cold on the day (Meteostat in training, forecast live)
  congestion  games in the last 7/30 days across all competitions, days since the
              last away game, UEFA match in the previous 4 days, home/away runs,
              breaks (international/winter), early-season games played
  motivation  league-table position, gap to the title / top four / drop zone,
              share of season left, dead rubbers
  referee     referee card rate and home-win bias (England and Scotland only)
  manager     days since the current head coach started, new-manager bounce,
              sack pressure (poor form + low table + not a new coach)
  halves      second-half drop and blown half-time leads (football-data HT scores)
  late        share of goals scored / conceded after 75 minutes (ESPN goal minutes)
"""

from __future__ import annotations

import bisect
import json
import math
from collections import defaultdict, deque
from datetime import date, timedelta
from pathlib import Path

NAN = float("nan")
CONTEXT_DIR = Path(__file__).resolve().parents[2] / "data" / "context"

GROUPS: dict[str, list[str]] = {
    "travel": ["dist_km", "tz_gap", "elev_home", "elev_diff"],
    "weather": ["rain_mm", "wind_kmh", "temp_max", "temp_min"],
    "congestion": ["n7_h", "n7_a", "n30_h", "n30_a", "since_away_h", "since_away_a", "euro4_h", "euro4_a",
                   "home_run_h", "away_run_a", "rest_all_h", "rest_all_a", "season_gp_h", "season_gp_a"],
    "motivation": ["pos_h", "pos_a", "gap_top_h", "gap_top_a", "gap_top4_h", "gap_top4_a", "gap_drop_h", "gap_drop_a",
                   "left_frac", "dead_h", "dead_a"],
    "referee": ["ref_cards", "ref_home_bias", "ref_n"],
    "manager": ["mgr_days_h", "mgr_days_a", "new_mgr_h", "new_mgr_a", "sack_h", "sack_a"],
    "halves": ["h2_drop_h", "h2_drop_a", "blown_h", "blown_a"],
    "late": ["late_for_h", "late_for_a", "late_against_h", "late_against_a"],
}
# Extra features for the corners and cards models.
SETPIECE_FEATURES = ["corn_f_h", "corn_a_h", "corn_f_a", "corn_a_a", "card_f_h", "card_a_h", "card_f_a", "card_a_a",
                     "lg_corners", "lg_cards"]


def _mean(values) -> float:
    values = [v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    return sum(values) / len(values) if values else NAN


def haversine(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def load_tables(directory: Path = CONTEXT_DIR) -> dict:
    out = {}
    for name in ("stadiums", "managers", "espn_names"):
        path = directory / f"{name}.json"
        out[name] = json.loads(path.read_text()) if path.exists() else {}
    return out


class FootballContext:
    def __init__(self, tables: dict | None = None) -> None:
        tables = tables if tables is not None else load_tables()
        self.stadiums: dict = tables.get("stadiums", {})
        self.managers: dict = {t: [(date.fromisoformat(r[0]), r[2]) for r in rows if r and r[0]]
                               for t, rows in tables.get("managers", {}).items()}
        self.espn_to_fd: dict = {v: k for k, v in tables.get("espn_names", {}).items()}
        # every match date per team across competitions: (date, is_home)
        self.dates: dict[str, list[date]] = defaultdict(list)
        self.away_dates: dict[str, list[date]] = defaultdict(list)
        self.euro_dates: dict[str, list[date]] = defaultdict(list)
        self.venue_run: dict[str, deque] = defaultdict(lambda: deque(maxlen=6))
        self.season_gp: dict[tuple, int] = defaultdict(int)
        self.table: dict[tuple, dict] = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # (league, season) -> team -> [pts, gp]
        self.league_size: dict[tuple, set] = defaultdict(set)
        self.ref: dict[str, list] = defaultdict(lambda: [0, 0.0, 0.0])  # games, home wins, cards
        self.lg_home: dict[str, deque] = defaultdict(lambda: deque(maxlen=400))
        self.lg_cards: dict[str, deque] = defaultdict(lambda: deque(maxlen=400))
        self.lg_corners: dict[str, deque] = defaultdict(lambda: deque(maxlen=400))
        self.halves: dict[str, deque] = defaultdict(lambda: deque(maxlen=12))
        self.leads: dict[str, deque] = defaultdict(lambda: deque(maxlen=20))
        self.late: dict[str, list] = defaultdict(list)  # (date, for_late, for_all, ag_late, ag_all)
        self.late_dates: dict[str, list] = {}
        self.ppg: dict[str, deque] = defaultdict(lambda: deque(maxlen=6))
        self.corners: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
        self.cards: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))

    # ------------------------------------------------------------ other competitions (ESPN)
    def add_espn(self, rows: list[dict], league_keys: set | None = None) -> None:
        """Register cup / European / league matches from ESPN for congestion and late goals.

        `league_keys` is the set of (date, fd_team) already known from football-data, so the
        same league match is not counted twice for congestion."""
        league_keys = league_keys or set()
        for r in rows:
            day = (r.get("start") or "")[:10]
            if not day:
                continue
            try:
                when = date.fromisoformat(day)
            except ValueError:
                continue
            euro = "UEFA" in (r.get("note") or "").upper() or r.get("league") in {"775", "776", "20296"}
            for side, tid in (("h", r.get("hid")), ("a", r.get("aid"))):
                team = self.espn_to_fd.get(tid)
                if not team:
                    continue
                if (when, team) not in league_keys:
                    bisect.insort(self.dates[team], when)
                    if side == "a":
                        bisect.insort(self.away_dates[team], when)
                if euro:
                    bisect.insort(self.euro_dates[team], when)
                gf, ga = (r.get("gh") or [], r.get("ga") or []) if side == "h" else (r.get("ga") or [], r.get("gh") or [])
                if gf or ga:
                    self.late[team].append((when, sum(1 for m in gf if m >= 75), len(gf), sum(1 for m in ga if m >= 75), len(ga)))

    def sort_late(self) -> None:
        for team, rows in self.late.items():
            rows.sort()
            self.late_dates[team] = [r[0] for r in rows]

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _count(dates: list[date], start: date, end: date) -> int:
        return bisect.bisect_left(dates, end) - bisect.bisect_left(dates, start)

    @staticmethod
    def _last_before(dates: list[date], when: date) -> date | None:
        i = bisect.bisect_left(dates, when)
        return dates[i - 1] if i else None

    def _late(self, team: str, when: date) -> tuple[float, float]:
        dates = self.late_dates.get(team)
        if not dates:
            return NAN, NAN
        i = bisect.bisect_left(dates, when)
        rows = self.late[team][max(0, i - 15):i]
        if len(rows) < 5:
            return NAN, NAN
        f_all = sum(r[2] for r in rows); a_all = sum(r[4] for r in rows)
        return ((sum(r[1] for r in rows) + 1) / (f_all + 4), (sum(r[3] for r in rows) + 1) / (a_all + 4))

    def _manager(self, team: str, when: date) -> float:
        rows = self.managers.get(team)
        if not rows:
            return NAN
        starts = [d for d, _ in rows if d <= when]
        if not starts:
            return NAN
        return float(min((when - max(starts)).days, 720))

    def manager_name(self, team: str, when: date) -> str | None:
        rows = [(d, n) for d, n in self.managers.get(team, []) if d <= when]
        return max(rows)[1] if rows else None

    def _table(self, league: str, season: str, team: str) -> tuple:
        tab = self.table[(league, season)]
        n = max(len(self.league_size[(league, season)]), 2)
        total_games = 2 * (n - 1)
        if team not in tab or not tab:
            return NAN, NAN, NAN, NAN, NAN, NAN
        order = sorted(tab.items(), key=lambda kv: (-kv[1][0], kv[1][1]))
        pts = tab[team][0]
        pos = [t for t, _ in order].index(team)
        lead = order[0][1][0]
        top4 = order[min(3, len(order) - 1)][1][0]
        drop_line = order[max(0, n - 4)][1][0] if len(order) >= n - 3 else NAN  # points of the last safe place
        left = max(total_games - tab[team][1], 0)
        left_frac = left / total_games if total_games else NAN
        scale = max(3.0 * left, 3.0)
        gap_drop = (pts - drop_line) / scale if drop_line == drop_line else NAN
        dead = 1.0 if (left <= 6 and (lead - pts) > 3 * left and (pts - top4) < -3 * left and gap_drop == gap_drop and gap_drop > 1.0) else 0.0
        return pos / max(n - 1, 1), (lead - pts) / scale, (top4 - pts) / scale, gap_drop, left_frac, dead

    # ------------------------------------------------------------ features
    def features(self, g: dict) -> dict[str, float]:
        home, away, when, league = g["home"], g["away"], g["date"], g["league"]
        season = g.get("season") or ""
        f: dict[str, float] = {}
        sh, sa = self.stadiums.get(home), self.stadiums.get(away)
        if sh and sa:
            f["dist_km"] = haversine(sh["lat"], sh["lon"], sa["lat"], sa["lon"])
            f["tz_gap"] = abs(sh["lon"] - sa["lon"]) / 15.0
        else:
            f["dist_km"] = f["tz_gap"] = NAN
        eh = (sh or {}).get("elev"); ea = (sa or {}).get("elev")
        f["elev_home"] = float(eh) if eh is not None else NAN
        f["elev_diff"] = float(eh) - float(ea) if eh is not None and ea is not None else NAN
        wx = g.get("wx") or (NAN, NAN, NAN, NAN)
        f["rain_mm"], f["wind_kmh"], f["temp_max"], f["temp_min"] = (NAN if v is None else float(v) for v in wx)
        for side, team in (("h", home), ("a", away)):
            dts = self.dates.get(team, [])
            f[f"n7_{side}"] = float(self._count(dts, when - timedelta(days=7), when))
            f[f"n30_{side}"] = float(self._count(dts, when - timedelta(days=30), when))
            last_away = self._last_before(self.away_dates.get(team, []), when)
            f[f"since_away_{side}"] = float(min((when - last_away).days, 60)) if last_away else NAN
            f[f"euro4_{side}"] = float(self._count(self.euro_dates.get(team, []), when - timedelta(days=4), when) > 0)
            last = self._last_before(dts, when)
            f[f"rest_all_{side}"] = float(min((when - last).days, 60)) if last else NAN
            f[f"season_gp_{side}"] = float(min(self.season_gp[(league, season, team)], 10))
            pos, gtop, gtop4, gdrop, left, dead = self._table(league, season, team)
            f[f"pos_{side}"], f[f"gap_top_{side}"], f[f"gap_top4_{side}"], f[f"gap_drop_{side}"], f[f"dead_{side}"] = pos, gtop, gtop4, gdrop, dead
            if side == "h":
                f["left_frac"] = left
            md = self._manager(team, when)
            f[f"mgr_days_{side}"] = md
            f[f"new_mgr_{side}"] = (1.0 if md <= 60 else 0.0) if md == md else NAN
            form = _mean(self.ppg[team])
            f[f"sack_{side}"] = 1.0 if (form == form and form < 0.25 and pos == pos and pos > 0.66 and (md != md or md > 120)) else 0.0
            hv = list(self.halves[team])
            f[f"h2_drop_{side}"] = _mean([h2 - h1 for h1, h2 in hv]) if len(hv) >= 4 else NAN
            ld = list(self.leads[team])
            f[f"blown_{side}"] = (sum(ld) + 1) / (len(ld) + 5) if ld else NAN
            lf, la = self._late(team, when)
            f[f"late_for_{side}"], f[f"late_against_{side}"] = lf, la
            f[f"corn_f_{side}"] = _mean([c[0] for c in self.corners[team]]); f[f"corn_a_{side}"] = _mean([c[1] for c in self.corners[team]])
            f[f"card_f_{side}"] = _mean([c[0] for c in self.cards[team]]); f[f"card_a_{side}"] = _mean([c[1] for c in self.cards[team]])
        runs = list(self.venue_run[home]); f["home_run_h"] = float(_run(runs, True))
        runs = list(self.venue_run[away]); f["away_run_a"] = float(_run(runs, False))
        ref = (g.get("referee") or "").strip()
        lg_cards = _mean(self.lg_cards[league]); lg_home = _mean(self.lg_home[league])
        if ref and lg_cards == lg_cards:
            n, hw, cards = self.ref[ref]
            k = 10.0
            f["ref_cards"] = (cards + k * lg_cards) / (n + k)
            f["ref_home_bias"] = (hw + k * lg_home) / (n + k) - lg_home
            f["ref_n"] = float(min(n, 100))
        else:
            f["ref_cards"] = f["ref_home_bias"] = f["ref_n"] = NAN
        f["lg_corners"] = _mean(self.lg_corners[league]); f["lg_cards"] = lg_cards
        return f

    def vector(self, f: dict, groups: list[str]) -> list[float]:
        return [f[name] for grp in groups for name in GROUPS[grp]]

    # ------------------------------------------------------------ update after the result
    def update(self, g: dict) -> None:
        home, away, when, league = g["home"], g["away"], g["date"], g["league"]
        season = g.get("season") or ""
        hs, as_ = g["hs"], g["as"]
        bisect.insort(self.dates[home], when)
        bisect.insort(self.dates[away], when)
        bisect.insort(self.away_dates[away], when)
        self.venue_run[home].append(True)
        self.venue_run[away].append(False)
        self.season_gp[(league, season, home)] += 1
        self.season_gp[(league, season, away)] += 1
        key = (league, season)
        self.league_size[key].update((home, away))
        tab = self.table[key]
        ph, pa = (3, 0) if hs > as_ else (0, 3) if hs < as_ else (1, 1)
        tab[home][0] += ph; tab[home][1] += 1
        tab[away][0] += pa; tab[away][1] += 1
        self.ppg[home].append(ph / 3); self.ppg[away].append(pa / 3)
        self.lg_home[league].append(1.0 if hs > as_ else 0.0)
        cards = None
        if g.get("hy") is not None and g.get("ay") is not None:
            cards = g["hy"] + g["ay"] + (g.get("hr") or 0) + (g.get("ar") or 0)
            self.lg_cards[league].append(cards)
            self.cards[home].append((g["hy"] + (g.get("hr") or 0), g["ay"] + (g.get("ar") or 0)))
            self.cards[away].append((g["ay"] + (g.get("ar") or 0), g["hy"] + (g.get("hr") or 0)))
        if g.get("hc") is not None and g.get("ac") is not None:
            self.lg_corners[league].append(g["hc"] + g["ac"])
            self.corners[home].append((g["hc"], g["ac"]))
            self.corners[away].append((g["ac"], g["hc"]))
        ref = (g.get("referee") or "").strip()
        if ref:
            r = self.ref[ref]
            r[0] += 1
            r[1] += 1.0 if hs > as_ else 0.0
            if cards is not None:
                r[2] += cards
            elif r[0] > 0:
                r[2] += _mean(self.lg_cards[league]) if self.lg_cards[league] else 0.0
        hh, ha = g.get("hthg"), g.get("htag")
        if hh is not None and ha is not None:
            self.halves[home].append((hh - ha, (hs - hh) - (as_ - ha)))
            self.halves[away].append((ha - hh, (as_ - ha) - (hs - hh)))
            if hh > ha:
                self.leads[home].append(1.0 if hs <= as_ else 0.0)
            elif ha > hh:
                self.leads[away].append(1.0 if as_ <= hs else 0.0)


def _run(flags: list[bool], value: bool) -> int:
    n = 0
    for f in reversed(flags):
        if f != value:
            break
        n += 1
    return n
