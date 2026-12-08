"""NBA and NFL: Elo win probabilities, with a normal model for the margin and the total."""

from __future__ import annotations

import csv
import gzip
import io
import logging
from datetime import date, timedelta

from app.config import settings
from app.data.espn import event_state, iter_competitions, scoreboard, side_name, side_score, window_days
from app.errors import PredictError
from app.models.points import PointsModel, blend_win_prob, over_prob, top_scores
from app.naming import NameIndex
from app.sports.common import Fixture, ScoredGame, confidence_payload, likely_line, pct, prediction_payload
from app.store import cache_path, cached_bytes

log = logging.getLogger("rdk.points")

NBA_ALIASES = {
    "los angeles clippers": "la clippers",
    "la clippers": "la clippers",
    "sixers": "philadelphia 76ers",
    "76ers": "philadelphia 76ers",
    "cavs": "cleveland cavaliers",
    "mavs": "dallas mavericks",
    "dubs": "golden state warriors",
    "warriors": "golden state warriors",
    "celtics": "boston celtics",
    "lakers": "los angeles lakers",
    "knicks": "new york knicks",
    "nets": "brooklyn nets",
    "heat": "miami heat",
    "bucks": "milwaukee bucks",
    "suns": "phoenix suns",
    "nuggets": "denver nuggets",
    "thunder": "oklahoma city thunder",
}

NFL_NAMES = {
    "ARI": "Arizona Cardinals", "ATL": "Atlanta Falcons", "BAL": "Baltimore Ravens",
    "BUF": "Buffalo Bills", "CAR": "Carolina Panthers", "CHI": "Chicago Bears",
    "CIN": "Cincinnati Bengals", "CLE": "Cleveland Browns", "DAL": "Dallas Cowboys",
    "DEN": "Denver Broncos", "DET": "Detroit Lions", "GB": "Green Bay Packers",
    "HOU": "Houston Texans", "IND": "Indianapolis Colts", "JAX": "Jacksonville Jaguars",
    "KC": "Kansas City Chiefs", "LA": "Los Angeles Rams", "LAC": "Los Angeles Chargers",
    "LV": "Las Vegas Raiders", "MIA": "Miami Dolphins", "MIN": "Minnesota Vikings",
    "NE": "New England Patriots", "NO": "New Orleans Saints", "NYG": "New York Giants",
    "NYJ": "New York Jets", "PHI": "Philadelphia Eagles", "PIT": "Pittsburgh Steelers",
    "SEA": "Seattle Seahawks", "SF": "San Francisco 49ers", "TB": "Tampa Bay Buccaneers",
    "TEN": "Tennessee Titans", "WAS": "Washington Commanders",
}

NFL_ALIASES = {
    "niners": "san francisco 49ers", "49ers": "san francisco 49ers",
    "pats": "new england patriots", "bucs": "tampa bay buccaneers",
    "jags": "jacksonville jaguars", "chiefs": "kansas city chiefs",
    "packers": "green bay packers", "eagles": "philadelphia eagles",
    "cowboys": "dallas cowboys", "ravens": "baltimore ravens",
    "bills": "buffalo bills", "dolphins": "miami dolphins",
    "jets": "new york jets", "giants": "new york giants",
    "commanders": "washington commanders", "rams": "los angeles rams",
    "chargers": "los angeles chargers", "raiders": "las vegas raiders",
}


def _f(value: str) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


class PointsSport:
    id = ""
    name = ""
    description = ""
    competition_id = ""
    competition_name = ""
    expected_label = "Expected points"
    use_mov = True
    k = 20.0
    person = False

    def __init__(self) -> None:
        self.games: list[ScoredGame] = []
        self.model = PointsModel()
        self.index = NameIndex()
        self.fixtures: list[Fixture] = []
        self.by_id: dict[str, Fixture] = {}
        self.available = True
        self.error: str | None = None
        self.data_through: str | None = None

    def load(self) -> None:
        try:
            games = self._dedupe(self._games())
            played = [g for g in games if g.hs is not None]
            if len(played) < 50:
                raise RuntimeError(f"not enough {self.name} results")
            self.games = games
            self.model.fit(games, k=self.k, use_mov=self.use_mov)
            self.data_through = max(g.date for g in played)
            seen: set[str] = set()
            for game in games:
                for name, key in ((game.home, game.home_key), (game.away, game.away_key)):
                    if key in seen:
                        continue
                    seen.add(key)
                    self.index.add(name, competition_id=self.competition_id, competition_name=self.competition_name, key=key)
            self._build_fixtures()
            log.info("%s ready: %s games through %s", self.id, len(played), self.data_through)
        except Exception as exc:
            self.available = False
            self.error = str(exc)
            log.exception("%s load failed", self.id)

    def _games(self) -> list[ScoredGame]:
        raise NotImplementedError

    @staticmethod
    def _dedupe(games: list[ScoredGame]) -> list[ScoredGame]:
        """Season files overlap (regular season + full schedule), so one game can
        appear twice. Keep one row per date and pairing, preferring a scored one."""
        best: dict[tuple, ScoredGame] = {}
        order: list[tuple] = []
        for g in games:
            key = (str(g.date)[:10], g.home_key, g.away_key)
            if key not in best:
                best[key] = g
                order.append(key)
            elif best[key].hs is None and g.hs is not None:
                best[key] = g
        return [best[k] for k in order]

    def _build_fixtures(self) -> None:
        today = date.today().isoformat()
        candidates = [g for g in self.games if g.hs is None and g.date >= today]
        candidates.sort(key=lambda game: (game.date, game.start_time or ""))
        chosen: list[ScoredGame] = []
        for game in candidates:
            duplicate = False
            for previous in chosen:
                if previous.home_key != game.home_key or previous.away_key != game.away_key:
                    continue
                try:
                    gap = abs((date.fromisoformat(game.date[:10]) - date.fromisoformat(previous.date[:10])).days)
                except ValueError:
                    gap = 9
                if gap <= 1:
                    duplicate = True
                    break
            if not duplicate:
                chosen.append(game)
        fixtures = []
        for game in chosen:
            fixture = Fixture(
                id=f"{self.id}_{game.event_id or game.date}_{game.home_key}".replace(" ", "-"),
                sport=self.id,
                competition_id=self.competition_id,
                competition_name=self.competition_name,
                start_time=game.start_time or game.date,
                home=game.home,
                away=game.away,
                home_key=game.home_key,
                away_key=game.away_key,
                extra={"moneyline": game.moneyline, "total_line": game.total_line, "neutral": game.neutral},
            )
            fixtures.append(fixture)
        fixtures.sort(key=lambda item: item.start_time or "")
        self.fixtures = fixtures[:80]
        self.by_id = {item.id: item for item in fixtures}

    def describe(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "participant": "team",
            "available": self.available,
            "error": self.error,
            "model": "Elo with margin-of-victory updates, normal margin and total",
            "data_through": self.data_through,
            "competitions": self.competitions(),
        }

    def competitions(self) -> list[dict]:
        played = sum(1 for g in self.games if g.hs is not None)
        return [{"id": self.competition_id, "name": self.competition_name, "matches": played}]

    def fixtures_public(self, competition: str | None, days: int) -> list[dict]:
        until = (date.today() + timedelta(days=max(1, min(days, 40)))).isoformat()
        return [f.public() for f in self.fixtures if (f.start_time or "")[:10] <= until]

    def suggest(self, query: str, competition: str | None, limit: int) -> list[dict]:
        return self.index.suggest(query, None, limit)

    def predict(self, *, home: str | None = None, away: str | None = None, fixture_id: str | None = None, **_ignored) -> dict:
        if not self.available:
            raise PredictError(self.error or f"{self.name} data is not loaded.", status=503)
        neutral = False
        moneyline = None
        total_line = None
        start = None
        if fixture_id:
            fixture = self.by_id.get(fixture_id)
            if fixture is None:
                raise PredictError("Fixture not found.", status=404)
            home_row = self.index.resolve(fixture.home)
            away_row = self.index.resolve(fixture.away)
            neutral = bool(fixture.extra.get("neutral"))
            moneyline = fixture.extra.get("moneyline")
            total_line = fixture.extra.get("total_line")
            start = fixture.start_time
            fixture_id = fixture.id
        else:
            home_row = self.index.resolve(home or "")
            away_row = self.index.resolve(away or "")
            if home_row.name == away_row.name:
                raise PredictError("Pick two different teams.")
            fixture = next((f for f in self.fixtures if f.home == home_row.name and f.away == away_row.name), None)
            if fixture:
                moneyline = fixture.extra.get("moneyline")
                total_line = fixture.extra.get("total_line")
                start = fixture.start_time
                fixture_id = fixture.id
                neutral = bool(fixture.extra.get("neutral"))
        return self._predict_rows(home_row, away_row, neutral, moneyline, total_line, start, fixture_id)

    def _predict_rows(self, home_row, away_row, neutral, moneyline, total_line, start, fixture_id) -> dict:
        model_p = self.model.win_probability(home_row.key, away_row.key, neutral=neutral)
        market_used = False
        blended = model_p
        if moneyline and moneyline[0] and moneyline[1]:
            blended = blend_win_prob(model_p, moneyline[0], moneyline[1], settings.market_weight)
            market_used = True
        home_pts, away_pts, total = self.model.expected_points(
            home_row.key, away_row.key, win_prob=blended, total_line=total_line
        )
        tie = self.model.tie_rate if self.model.tie_rate >= 0.004 else 0.0
        p_home = (1 - tie) * blended
        p_away = (1 - tie) * (1 - blended)
        outcomes = [
            {"key": "home", "label": home_row.name, "probability": p_home},
            {"key": "away", "label": away_row.name, "probability": p_away},
        ]
        if tie:
            outcomes.insert(1, {"key": "tie", "label": "Tie", "probability": tie})
        line = float(total_line) if total_line else round(total * 2) / 2
        if abs(line - round(line)) < 1e-6:
            line = line - 0.5
        over = over_prob(total, self.model.sigma_total, line)
        scores = top_scores(
            home_pts, away_pts, self.model.sigma_margin, self.model.sigma_total, allow_ties=tie > 0
        )
        samples = (self.model.elo.played.get(home_row.key, 0), self.model.elo.played.get(away_row.key, 0))
        conf = 0.55 + (0.12 if min(samples) >= 30 else 0) - (0.15 if min(samples) < 10 else 0)
        if market_used:
            conf += 0.05
        conf = max(0.28, min(0.8, conf))
        leader = home_row.name if p_home >= p_away else away_row.name
        leader_p = max(p_home, p_away)
        factors = [
            f"Home edge in the Elo fit is {self.model.home_adv:.0f} rating points, chosen so predicted home wins match the historical rate.",
            f"Margin noise is about {self.model.sigma_margin:.1f} points; total noise is about {self.model.sigma_total:.1f}.",
            f"{home_row.name} Elo {self.model.elo.get(home_row.key):.0f}, {away_row.name} Elo {self.model.elo.get(away_row.key):.0f}.",
        ]
        if market_used:
            factors.append("The listed moneyline was de-vigged and blended with the Elo probability. The total was pulled toward the listed total.")
        else:
            factors.append("No market price was blended into this matchup.")
        return prediction_payload(
            sport=self.id,
            sport_name=self.name,
            competition_id=self.competition_id,
            competition_name=self.competition_name,
            fixture_id=fixture_id,
            start_time=start,
            home=home_row.name,
            away=away_row.name,
            model="Elo + normal margin/total" + (" + market" if market_used else ""),
            confidence=confidence_payload(conf, "Confidence follows sample size and whether a market price was available. Exact scores in high-scoring sports are low-probability events."),
            outcomes=outcomes,
            expected={"label": self.expected_label, "home": round(home_pts, 1), "away": round(away_pts, 1)},
            most_likely_scores=[{"label": f"{h}–{a}", "probability": p} for h, a, p in scores],
            markets=[{
                "key": "total",
                "label": f"Over/under {line:g} points",
                "selections": [
                    {"label": f"Over {line:g}", "probability": over},
                    {"label": f"Under {line:g}", "probability": 1 - over},
                ],
            }],
            ratings={
                "home": {"name": home_row.name, "elo": round(self.model.elo.get(home_row.key), 1)},
                "away": {"name": away_row.name, "elo": round(self.model.elo.get(away_row.key), 1)},
            },
            analysis={
                "summary": (
                    f"{likely_line(leader, 'home' if leader == home_row.name else 'away', leader_p, person=self.person)} "
                    f"The expected score is {home_pts:.0f}–{away_pts:.0f}. "
                    f"The single most likely exact score on the grid is {scores[0][0]}–{scores[0][1]} ({pct(scores[0][2])}), "
                    "which is still only a small slice of the distribution."
                ),
                "form": f"{home_row.name}: {self.model.elo.form(home_row.key)} {away_row.name}: {self.model.elo.form(away_row.key)}",
                "head_to_head": self._h2h(home_row.name, away_row.name),
                "key_factors": factors,
                "confidence_note": "Elo is updated with a margin-of-victory multiplier, so blowouts move ratings more than narrow wins, and upsets move them more than expected ones.",
            },
            market_used=market_used,
            data_through=self.data_through,
        )

    def _h2h(self, home: str, away: str) -> str:
        rows = [g for g in self.games if g.hs is not None and {g.home, g.away} == {home, away}][-6:]
        if not rows:
            return "No head-to-head in this sample."
        wins = {home: 0, away: 0}
        for game in rows:
            if game.hs == game.as_:
                continue
            winner = game.home if game.hs > game.as_ else game.away
            wins[winner] = wins.get(winner, 0) + 1
        last = rows[-1]
        return (
            f"Last {len(rows)} meetings: {home} {wins.get(home, 0)}, {away} {wins.get(away, 0)}. "
            f"Latest: {last.home} {int(last.hs)}–{int(last.as_)} {last.away} on {last.date}."
        )


class Basketball(PointsSport):
    id = "basketball"
    name = "Basketball"
    description = "NBA games. Elo win probability, with a normal model for the margin and the points total."
    competition_id = "nba"
    competition_name = "NBA"
    k = 20.0

    def __init__(self) -> None:
        super().__init__()
        self.index = NameIndex(NBA_ALIASES)

    def _games(self) -> list[ScoredGame]:
        games: dict[str, ScoredGame] = {}
        for year in range(2016, 2028):
            url = (
                "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
                f"nba_stats_schedules/nba_schedule_{year}.csv.gz"
            )
            path = cache_path("nba", f"schedule_{year}.csv.gz")
            try:
                raw = cached_bytes(url, path, max_age_hours=settings.refresh_hours, timeout=40)
                text = gzip.decompress(raw).decode("utf-8", "replace")
            except Exception:
                continue
            for row in csv.DictReader(io.StringIO(text)):
                home, away = row.get("home_team_name", ""), row.get("away_team_name", "")
                if not home or not away or not row.get("game_date"):
                    continue
                hs, as_ = _f(row.get("home_pts", "")), _f(row.get("away_pts", ""))
                both = hs is not None and as_ is not None
                games[row["game_id"]] = ScoredGame(
                    date=row["game_date"],
                    home=home,
                    away=away,
                    home_key=self.index.key_of(home),
                    away_key=self.index.key_of(away),
                    hs=hs if both else None,
                    as_=as_ if both else None,
                    event_id=row["game_id"],
                    competition="nba",
                    start_time=row["game_date"],
                )
        self._overlay_espn(games)
        return list(games.values())

    def _overlay_espn(self, games: dict[str, ScoredGame]) -> None:
        by_match = {(g.date, g.home_key, g.away_key): key for key, g in games.items()}
        for day in window_days(date.today() - timedelta(days=2), 12):
            payload = scoreboard("basketball", "nba", day, max_age_hours=3)
            for event, comp in iter_competitions(payload):
                state = event_state(comp, event)
                home = away = None
                hs = as_ = None
                for side in comp.get("competitors") or []:
                    if side.get("homeAway") == "home":
                        home, hs = side_name(side), side_score(side)
                    elif side.get("homeAway") == "away":
                        away, as_ = side_name(side), side_score(side)
                if not home or not away:
                    continue
                start = (comp.get("date") or event.get("date") or "")[:10] or day
                home_key, away_key = self.index.key_of(home), self.index.key_of(away)
                final = state == "post" and hs is not None and as_ is not None
                existing = by_match.get((start, home_key, away_key))
                if existing:
                    current = games[existing]
                    if final and current.hs is None:
                        current.hs, current.as_ = hs, as_
                    if comp.get("date"):
                        current.start_time = comp.get("date")
                    continue
                key = f"espn-{event.get('id') or start}-{home_key}"
                games[key] = ScoredGame(
                    date=start,
                    home=home,
                    away=away,
                    home_key=home_key,
                    away_key=away_key,
                    hs=hs if final else None,
                    as_=as_ if final else None,
                    neutral=bool(comp.get("neutralSite")),
                    event_id=key,
                    start_time=comp.get("date") or event.get("date"),
                )
                by_match[(start, home_key, away_key)] = key


class AmericanFootball(PointsSport):
    id = "american_football"
    name = "American football"
    description = "NFL games from nflverse schedules, including listed moneylines and totals when present."
    competition_id = "nfl"
    competition_name = "NFL"
    k = 20.0

    def __init__(self) -> None:
        super().__init__()
        self.index = NameIndex(NFL_ALIASES)

    def _games(self) -> list[ScoredGame]:
        url = "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv"
        path = cache_path("nfl", "games.csv")
        raw = cached_bytes(url, path, max_age_hours=settings.refresh_hours, timeout=60)
        games = []
        for row in csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))):
            try:
                season = int(row.get("season") or 0)
            except ValueError:
                continue
            if season < 2012 or row.get("game_type") not in {"REG", "POST"}:
                continue
            home_abbr, away_abbr = row.get("home_team", ""), row.get("away_team", "")
            home = NFL_NAMES.get(home_abbr, home_abbr)
            away = NFL_NAMES.get(away_abbr, away_abbr)
            if not home or not away or not row.get("gameday"):
                continue
            hs, as_ = _f(row.get("home_score")), _f(row.get("away_score"))
            both = hs is not None and as_ is not None
            ml_h, ml_a = _f(row.get("home_moneyline")), _f(row.get("away_moneyline"))
            kick = row.get("gametime") or ""
            start = f"{row['gameday']}T{kick}:00" if kick else row["gameday"]
            games.append(
                ScoredGame(
                    date=row["gameday"],
                    home=home,
                    away=away,
                    home_key=self.index.key_of(home),
                    away_key=self.index.key_of(away),
                    hs=hs if both else None,
                    as_=as_ if both else None,
                    neutral=(row.get("location") or "").lower() == "neutral",
                    event_id=row.get("game_id") or f"{row['gameday']}-{home_abbr}",
                    start_time=start,
                    moneyline=(ml_h, ml_a) if ml_h and ml_a else None,
                    total_line=_f(row.get("total_line")),
                )
            )
        return games
