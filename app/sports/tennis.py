"""ATP and WTA match Elo, with a separate rating on each surface."""

from __future__ import annotations

import csv
import io
import logging
from collections import defaultdict, deque
from datetime import date, timedelta

from app.config import settings
from app.data.espn import event_state, iter_competitions, scoreboard, side_name
from app.errors import PredictError
from app.models.elo import EloTable, win_probability
from app.naming import NameIndex
from app.sports.common import Fixture, confidence_payload, likely_line, pct, prediction_payload
from app.store import cache_path, cached_bytes

log = logging.getLogger("rdk.tennis")

SLAMS = ("australian open", "roland garros", "french open", "wimbledon", "us open")


def _date(value: str) -> date | None:
    value = (value or "")[:8]
    if len(value) == 8 and value.isdigit():
        try:
            return date(int(value[:4]), int(value[4:6]), int(value[6:8]))
        except ValueError:
            return None
    return None


def _match_prob_from_set(p: float, best_of: int) -> float:
    q = 1 - p
    if best_of >= 5:
        return p**3 * (1 + 3 * q + 6 * q**2)
    return p**2 * (3 - 2 * p)


def _set_prob(p_match: float, best_of: int) -> float:
    lo, hi = 0.01, 0.99
    for _ in range(36):
        mid = (lo + hi) / 2
        if _match_prob_from_set(mid, best_of) < p_match:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


class Tennis:
    id = "tennis"
    name = "Tennis"
    description = "ATP and WTA. Surface Elo from open match files. Women's results in the public archive stop earlier than the men's feed."
    participant = "player"

    def __init__(self) -> None:
        self.overall = {"atp": EloTable(k=26), "wta": EloTable(k=26)}
        self.surface: dict[tuple[str, str], EloTable] = defaultdict(lambda: EloTable(k=26))
        self.recent: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
        self.h2h: dict[tuple[str, str], list] = defaultdict(list)
        self.index = NameIndex()
        self.fixtures: list[Fixture] = []
        self.by_id: dict[str, Fixture] = {}
        self.through = {"atp": None, "wta": None}
        self.available = True
        self.error = None
        self.played_counts: dict[str, int] = defaultdict(int)

    def load(self) -> None:
        try:
            matches = []
            for year in range(2014, 2027):
                matches.extend(self._read_tour("atp", year))
                matches.extend(self._read_tour("wta", year))
            matches.sort(key=lambda m: (m["date"], m["tour"]))
            if len(matches) < 1000:
                raise RuntimeError("not enough tennis matches")
            active_after = date.today() - timedelta(days=550)
            active = {
                (m["tour"], player)
                for m in matches
                if m["date"] >= active_after
                for player in (m["winner"], m["loser"])
            }
            seen: set[tuple[str, str]] = set()
            for match in matches:
                tour, surface = match["tour"], match["surface"]
                k = {"G": 32, "M": 28, "F": 28, "A": 24}.get(match["level"], 20)
                self.overall[tour].k = k
                self.surface[(tour, surface)].k = k
                self.overall[tour].update(match["winner"], match["loser"], 1, 0, when=match["date"].isoformat())
                self.surface[(tour, surface)].update(match["winner"], match["loser"], 1, 0, when=match["date"].isoformat())
                self.recent[match["winner"]].append(("W", match["loser"], match["date"], surface, tour))
                self.recent[match["loser"]].append(("L", match["winner"], match["date"], surface, tour))
                self.h2h[tuple(sorted((match["winner"], match["loser"])))].append(match)
                self.played_counts[match["winner"]] += 1
                self.played_counts[match["loser"]] += 1
                self.through[tour] = match["date"].isoformat()
                for player in (match["winner"], match["loser"]):
                    key = (tour, player)
                    if key in seen:
                        continue
                    seen.add(key)
                    extra = "active" if (tour, player) in active else None
                    self.index.add(player, competition_id=tour, competition_name=tour.upper(), extra=extra)
            self._fixtures()
            log.info("tennis ready atp through %s, wta through %s", self.through["atp"], self.through["wta"])
        except Exception as exc:
            self.available = False
            self.error = str(exc)
            log.exception("tennis load failed")

    def _read_tour(self, tour: str, year: int) -> list[dict]:
        if tour == "atp":
            url = f"https://stats.tennismylife.org/data/{year}.csv"
            path = cache_path("tennis", f"atp_{year}.csv")
        else:
            url = f"https://raw.githubusercontent.com/Aneeshers/tennis-sackmann-archive/master/wta/wta_matches_{year}.csv"
            path = cache_path("tennis", f"wta_{year}.csv")
        try:
            raw = cached_bytes(url, path, max_age_hours=24 * 7, timeout=40)
        except Exception:
            if tour == "atp":
                url = f"https://raw.githubusercontent.com/Aneeshers/tennis-sackmann-archive/master/atp/atp_matches_{year}.csv"
                path = cache_path("tennis", f"atp_archive_{year}.csv")
                try:
                    raw = cached_bytes(url, path, max_age_hours=24 * 14, timeout=40)
                except Exception:
                    return []
            else:
                return []
        rows = []
        for row in csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))):
            winner, loser = (row.get("winner_name") or "").strip(), (row.get("loser_name") or "").strip()
            played = _date(row.get("tourney_date") or "")
            if not winner or not loser or played is None:
                continue
            surface = (row.get("surface") or "Hard").title()
            if surface not in {"Hard", "Clay", "Grass"}:
                surface = "Hard"
            rows.append({
                "tour": tour, "date": played, "winner": winner, "loser": loser, "surface": surface,
                "level": (row.get("tourney_level") or "A").strip() or "A",
                "tournament": row.get("tourney_name") or "",
                "best_of": 5 if (row.get("tourney_level") == "G" and tour == "atp") else 3,
            })
        return rows

    def _fixtures(self) -> None:
        fixtures = []
        for tour, league in (("atp", "atp"), ("wta", "wta")):
            payload = scoreboard("tennis", league, max_age_hours=4)
            for event, comp in iter_competitions(payload):
                state = event_state(comp, event)
                if state not in {"pre", "in"}:
                    continue
                names = [side_name(side) for side in comp.get("competitors") or []]
                names = [name for name in names if name]
                if len(names) < 2:
                    continue
                tournament = event.get("name") or ""
                start = comp.get("date") or event.get("date")
                best = 5 if tour == "atp" and any(s in tournament.lower() for s in SLAMS) else 3
                surface = "Hard"
                for token, label in (("clay", "Clay"), ("grass", "Grass"), ("hard", "Hard")):
                    if token in tournament.lower():
                        surface = label
                fixture = Fixture(
                    id=f"tennis_{tour}_{comp.get('id') or start}_{names[0]}".replace(" ", "-"),
                    sport=self.id, competition_id=tour, competition_name=f"{tour.upper()} · {tournament}",
                    start_time=start, home=names[0], away=names[1],
                    status="live" if state == "in" else "scheduled",
                    extra={"surface": surface, "best_of": best, "tournament": tournament},
                )
                fixtures.append(fixture)
        self.fixtures = fixtures
        self.by_id = {f.id: f for f in fixtures}

    def describe(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description, "participant": "player",
            "available": self.available, "error": self.error,
            "model": "Surface-blended Elo; set scores assume independent sets",
            "data_through": f"ATP {self.through.get('atp')}, WTA {self.through.get('wta')}",
            "competitions": [
                {"id": "atp", "name": "ATP", "matches": self.overall["atp"].played and sum(self.overall["atp"].played.values()) // 2},
                {"id": "wta", "name": "WTA", "matches": self.overall["wta"].played and sum(self.overall["wta"].played.values()) // 2},
            ],
        }

    def competitions(self) -> list[dict]:
        return [
            {"id": "atp", "name": "ATP", "matches": None},
            {"id": "wta", "name": "WTA", "matches": None},
        ]

    def fixtures_public(self, competition: str | None, days: int) -> list[dict]:
        rows = []
        for fixture in self.fixtures:
            if competition and not fixture.competition_id.startswith(competition):
                continue
            rows.append(fixture.public())
        return rows

    def suggest(self, query: str, competition: str | None, limit: int) -> list[dict]:
        return self.index.suggest(query, competition, limit)

    def predict(self, *, home: str | None = None, away: str | None = None, competition: str | None = None, fixture_id: str | None = None, surface: str | None = None, best_of: int | None = None, **_ignored) -> dict:
        if not self.available:
            raise PredictError(self.error or "Tennis data is not loaded.", status=503)
        start = None
        tournament = None
        if fixture_id:
            fixture = self.by_id.get(fixture_id)
            if not fixture:
                raise PredictError("Fixture not found.", status=404)
            home_row = self.index.resolve(fixture.home, fixture.competition_id)
            away_row = self.index.resolve(fixture.away, fixture.competition_id)
            surface = surface or fixture.extra.get("surface")
            best_of = best_of or fixture.extra.get("best_of")
            start = fixture.start_time
            tournament = fixture.extra.get("tournament")
            competition = fixture.competition_id
            fixture_id = fixture.id
        else:
            home_row = self.index.resolve(home or "", competition)
            away_row = self.index.resolve(away or "", home_row.competition_id)
            if home_row.competition_id != away_row.competition_id:
                raise PredictError("Pick two players from the same tour, ATP or WTA.", status=409, candidates=[home_row.public(), away_row.public()])
            competition = home_row.competition_id
        if home_row.name == away_row.name:
            raise PredictError("Pick two different players.")
        tour = competition or home_row.competition_id
        surface_name = (surface or "").title()
        if surface_name not in {"Hard", "Clay", "Grass"}:
            surface_name = ""
        best = 5 if best_of == 5 else 3
        p = self._probability(tour, home_row.name, away_row.name, surface_name)
        p_set = _set_prob(p, best)
        q = 1 - p_set
        if best == 5:
            scores = [
                (f"{home_row.name} 3–0", p_set**3),
                (f"{home_row.name} 3–1", 3 * p_set**3 * q),
                (f"{home_row.name} 3–2", 6 * p_set**3 * q**2),
                (f"{away_row.name} 3–0", q**3),
                (f"{away_row.name} 3–1", 3 * q**3 * p_set),
                (f"{away_row.name} 3–2", 6 * q**3 * p_set**2),
            ]
        else:
            scores = [
                (f"{home_row.name} 2–0", p_set**2),
                (f"{home_row.name} 2–1", 2 * p_set**2 * q),
                (f"{away_row.name} 2–0", q**2),
                (f"{away_row.name} 2–1", 2 * q**2 * p_set),
            ]
        scores.sort(key=lambda item: item[1], reverse=True)
        n_home = self.played_counts.get(home_row.name, 0)
        n_away = self.played_counts.get(away_row.name, 0)
        conf = 0.42
        if min(n_home, n_away) >= 40:
            conf += 0.18
        elif min(n_home, n_away) < 10:
            conf -= 0.12
        if surface_name:
            conf += 0.04
        if tour == "wta":
            conf -= 0.06
        conf = max(0.24, min(0.78, conf))
        through = self.through.get(tour)
        stale = ""
        if through:
            age = (date.today() - date.fromisoformat(through)).days
            if age > 45:
                stale = f" {tour.upper()} results in this file run through {through}, so recent form may be missing."
                conf = min(conf, 0.5)
        leader = home_row.name if p >= 0.5 else away_row.name
        return prediction_payload(
            sport=self.id, sport_name=self.name, competition_id=tour, competition_name=tour.upper(),
            fixture_id=fixture_id, start_time=start, home=home_row.name, away=away_row.name,
            model="Surface Elo, independent sets",
            confidence=confidence_payload(conf, "Confidence follows how many tour matches each player has in the file, and how fresh that file is." + stale),
            outcomes=[
                {"key": "home", "label": home_row.name, "probability": p},
                {"key": "away", "label": away_row.name, "probability": 1 - p},
            ],
            expected={"label": f"Set-win probability ({'best of 5' if best == 5 else 'best of 3'})", "home": round(p_set, 3), "away": round(1 - p_set, 3)},
            most_likely_scores=[{"label": label, "probability": prob} for label, prob in scores],
            ratings={
                "home": {"name": home_row.name, "elo": round(self.overall[tour].get(home_row.name), 1)},
                "away": {"name": away_row.name, "elo": round(self.overall[tour].get(away_row.name), 1)},
            },
            analysis={
                "summary": (
                    f"{likely_line(leader, 'home' if leader == home_row.name else 'away', p if leader == home_row.name else 1 - p, person=True)} "
                    f"Assuming best of {best}"
                    + (f" on {surface_name.lower()}" if surface_name else " on an unspecified surface")
                    + f". The most likely set score is {scores[0][0]} ({pct(scores[0][1])})."
                    + (f" Tournament: {tournament}." if tournament else "")
                ),
                "form": f"{home_row.name}: {self._form(home_row.name)} {away_row.name}: {self._form(away_row.name)}",
                "head_to_head": self._h2h_text(home_row.name, away_row.name),
                "key_factors": [
                    "Overall Elo and the surface Elo are blended. A thin surface sample leans back toward the overall rating.",
                    "Set scores assume each set is an independent draw at the implied set probability. They are not a point-by-point model.",
                    f"Data through ATP {self.through.get('atp')} and WTA {self.through.get('wta')}.",
                ],
                "confidence_note": "Jeff Sackmann's WTA archive, mirrored for this app, currently ends earlier than the men's file. That limit is stated rather than papered over.",
            },
            data_through=f"ATP {self.through.get('atp')}; WTA {self.through.get('wta')}",
            warnings=[stale.strip()] if stale else [],
        )

    def _probability(self, tour: str, home: str, away: str, surface: str) -> float:
        overall = win_probability(self.overall[tour].get(home), self.overall[tour].get(away))
        if not surface:
            return overall
        table = self.surface[(tour, surface)]
        sample = min(table.played.get(home, 0), table.played.get(away, 0))
        surface_p = win_probability(table.get(home), table.get(away))
        weight = 0.65 if sample >= 8 else 0.35 if sample >= 3 else 0.0
        return weight * surface_p + (1 - weight) * overall

    def _form(self, name: str) -> str:
        rows = list(self.recent.get(name, []))[-5:]
        if not rows:
            return "no matches in the file."
        return " ".join(item[0] for item in rows) + " (most recent last)."

    def _h2h_text(self, a: str, b: str) -> str:
        rows = self.h2h.get(tuple(sorted((a, b))), [])[-8:]
        if not rows:
            return "No tour-level head-to-head in this file."
        wins = sum(1 for match in rows if match["winner"] == a)
        last = rows[-1]
        return f"Last {len(rows)} meetings: {a} {wins}, {b} {len(rows) - wins}. Latest: {last['winner']} beat {last['loser']} on {last['date'].isoformat()} ({last['surface']})."
