"""NHL final scores. Low-scoring, so the same Poisson family as football is used."""

from __future__ import annotations

import csv
import io
import logging
from collections import defaultdict
from datetime import date, timedelta

from app.config import settings
from app.errors import PredictError
from app.models.goals import (
    both_teams_score,
    expected_goals,
    fit_goals,
    goal_matrix,
    outcome_probs,
    over_under,
    remove_ties,
    top_scorelines,
)
from app.naming import NameIndex
from app.sports.common import Fixture, confidence_payload, likely_line, matrix_payload, pct, prediction_payload
from app.store import cache_path, cached_bytes

log = logging.getLogger("rdk.hockey")

NAMES = {
    "ANA": "Anaheim Ducks", "BOS": "Boston Bruins", "BUF": "Buffalo Sabres",
    "CAR": "Carolina Hurricanes", "CBJ": "Columbus Blue Jackets", "CGY": "Calgary Flames",
    "CHI": "Chicago Blackhawks", "COL": "Colorado Avalanche", "DAL": "Dallas Stars",
    "DET": "Detroit Red Wings", "EDM": "Edmonton Oilers", "FLA": "Florida Panthers",
    "LAK": "Los Angeles Kings", "MIN": "Minnesota Wild", "MTL": "Montreal Canadiens",
    "NJD": "New Jersey Devils", "NSH": "Nashville Predators", "NYI": "New York Islanders",
    "NYR": "New York Rangers", "OTT": "Ottawa Senators", "PHI": "Philadelphia Flyers",
    "PIT": "Pittsburgh Penguins", "SEA": "Seattle Kraken", "SJS": "San Jose Sharks",
    "STL": "St. Louis Blues", "TBL": "Tampa Bay Lightning", "TOR": "Toronto Maple Leafs",
    "UTA": "Utah Mammoth", "VAN": "Vancouver Canucks", "VGK": "Vegas Golden Knights",
    "WPG": "Winnipeg Jets", "WSH": "Washington Capitals", "ARI": "Arizona Coyotes",
}

ALIASES = {
    "habs": "montreal canadiens", "canadiens": "montreal canadiens",
    "leafs": "toronto maple leafs", "maple leafs": "toronto maple leafs",
    "bolts": "tampa bay lightning", "lightning": "tampa bay lightning",
    "avs": "colorado avalanche", "knights": "vegas golden knights",
    "golden knights": "vegas golden knights", "wild": "minnesota wild",
    "jackets": "columbus blue jackets", "blue jackets": "columbus blue jackets",
    "wings": "detroit red wings", "red wings": "detroit red wings",
    "hawks": "chicago blackhawks", "blackhawks": "chicago blackhawks",
    "pens": "pittsburgh penguins", "penguins": "pittsburgh penguins",
    "isles": "new york islanders", "islanders": "new york islanders",
    "rangers": "new york rangers", "devils": "new jersey devils",
    "sens": "ottawa senators", "senators": "ottawa senators",
    "flames": "calgary flames", "oilers": "edmonton oilers",
    "canucks": "vancouver canucks", "jets": "winnipeg jets",
    "preds": "nashville predators", "predators": "nashville predators",
    "kraken": "seattle kraken", "sharks": "san jose sharks",
    "blues": "st louis blues", "stars": "dallas stars",
    "panthers": "florida panthers", "bruins": "boston bruins",
    "sabres": "buffalo sabres", "caps": "washington capitals",
    "capitals": "washington capitals", "flyers": "philadelphia flyers",
    "ducks": "anaheim ducks", "kings": "los angeles kings",
    "utah hockey club": "utah mammoth", "utah": "utah mammoth",
}


class IceHockey:
    id = "ice_hockey"
    name = "Ice hockey"
    description = "NHL final scores, including overtime and shootouts as recorded. Tied final scores are not predicted because this sample does not contain them."
    participant = "team"

    def __init__(self) -> None:
        self.matches: list[dict] = []
        self.model = None
        self.index = NameIndex(ALIASES)
        self.fixtures: list[Fixture] = []
        self.by_id: dict[str, Fixture] = {}
        self.available = True
        self.error = None
        self.data_through = None

    def load(self) -> None:
        try:
            rows = []
            for year in range(2018, 2028):
                url = (
                    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
                    f"nhl_schedules/nhl_schedule_{year}.csv"
                )
                path = cache_path("nhl", f"schedule_{year}.csv")
                try:
                    raw = cached_bytes(url, path, max_age_hours=settings.refresh_hours, timeout=40)
                except Exception:
                    continue
                for row in csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))):
                    if row.get("game_type") not in {"R", "P", ""}:
                        continue
                    home = NAMES.get(row.get("home_team_abbr", ""), "")
                    away = NAMES.get(row.get("away_team_abbr", ""), "")
                    if not home or not away or not row.get("game_date"):
                        continue
                    hs, as_ = row.get("home_score") or "", row.get("away_score") or ""
                    played = hs != "" and as_ != ""
                    item = {
                        "date": date.fromisoformat(row["game_date"][:10]),
                        "home": home,
                        "away": away,
                        "hg": int(hs) if played else None,
                        "ag": int(as_) if played else None,
                        "start": row.get("game_time") or row["game_date"],
                        "id": row.get("game_id") or row["game_date"] + home,
                    }
                    rows.append(item)
            played = [r for r in rows if r["hg"] is not None]
            if len(played) < 200:
                raise RuntimeError("not enough NHL results")
            played.sort(key=lambda r: r["date"])
            self.matches = played
            self.data_through = played[-1]["date"].isoformat()
            self.model = fit_goals(
                [(r["date"], r["home"], r["away"], r["hg"], r["ag"]) for r in played],
                half_life_days=160,
                joint_mle=True,
            )
            for team in {r["home"] for r in rows} | {r["away"] for r in rows}:
                self.index.add(team, competition_id="nhl", competition_name="NHL")
            today = date.today().isoformat()
            fixtures = []
            for row in rows:
                if row["hg"] is not None or row["date"].isoformat() < today:
                    continue
                fixture = Fixture(
                    id=f"nhl_{row['id']}",
                    sport=self.id,
                    competition_id="nhl",
                    competition_name="NHL",
                    start_time=row["start"],
                    home=row["home"],
                    away=row["away"],
                )
                fixtures.append(fixture)
            self.fixtures = sorted(fixtures, key=lambda f: f.start_time or "")[:60]
            self.by_id = {f.id: f for f in self.fixtures}
            log.info("hockey ready: %s games through %s", len(played), self.data_through)
        except Exception as exc:
            self.available = False
            self.error = str(exc)
            log.exception("hockey load failed")

    def describe(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description, "participant": "team",
            "available": self.available, "error": self.error,
            "model": "Dixon-Coles / Maher goals, ties removed at prediction time",
            "data_through": self.data_through,
            "competitions": [{"id": "nhl", "name": "NHL", "matches": len(self.matches)}],
        }

    def competitions(self) -> list[dict]:
        return [{"id": "nhl", "name": "NHL", "matches": len(self.matches)}]

    def fixtures_public(self, competition: str | None, days: int) -> list[dict]:
        until = (date.today() + timedelta(days=max(1, min(days, 30)))).isoformat()
        return [f.public() for f in self.fixtures if (f.start_time or "")[:10] <= until]

    def suggest(self, query: str, competition: str | None, limit: int) -> list[dict]:
        return self.index.suggest(query, None, limit)

    def predict(self, *, home: str | None = None, away: str | None = None, fixture_id: str | None = None, **_ignored) -> dict:
        if not self.available or self.model is None:
            raise PredictError(self.error or "NHL data is not loaded.", status=503)
        start = None
        if fixture_id:
            fixture = self.by_id.get(fixture_id)
            if fixture is None:
                raise PredictError("Fixture not found.", status=404)
            home_row, away_row, start, fixture_id = self.index.resolve(fixture.home), self.index.resolve(fixture.away), fixture.start_time, fixture.id
        else:
            home_row, away_row = self.index.resolve(home or ""), self.index.resolve(away or "")
            if home_row.name == away_row.name:
                raise PredictError("Pick two different teams.")
            fixture = next((f for f in self.fixtures if f.home == home_row.name and f.away == away_row.name), None)
            if fixture:
                start, fixture_id = fixture.start_time, fixture.id
        lam_h, lam_a = self.model.lambdas(home_row.name, away_row.name)
        matrix = remove_ties(goal_matrix(lam_h, lam_a, self.model.rho, max_goals=9))
        home_p, draw_p, away_p = outcome_probs(matrix)
        # draw mass should be ~0 after remove_ties; fold any remainder into the two sides.
        if draw_p > 0:
            home_p += draw_p * home_p / max(home_p + away_p, 1e-6)
            away_p = 1 - home_p
        gh, ga = expected_goals(matrix)
        top = top_scorelines(matrix, 5)
        over, under = over_under(matrix, 5.5)
        over6, under6 = over_under(matrix, 6.5)
        yes, no = both_teams_score(matrix)
        leader, key, prob = (home_row.name, "home", home_p) if home_p >= away_p else (away_row.name, "away", away_p)
        return prediction_payload(
            sport=self.id, sport_name=self.name, competition_id="nhl", competition_name="NHL",
            fixture_id=fixture_id, start_time=start, home=home_row.name, away=away_row.name,
            model=self.model.method + " (final score, ties removed)",
            confidence=confidence_payload(0.58, "Medium confidence. NHL final scores include overtime and shootout winners, so one-goal games are a bit inflated."),
            outcomes=[
                {"key": "home", "label": home_row.name, "probability": home_p},
                {"key": "away", "label": away_row.name, "probability": away_p},
            ],
            expected={"label": "Expected goals", "home": round(gh, 2), "away": round(ga, 2)},
            most_likely_scores=[{"label": f"{h}–{a}", "probability": p} for h, a, p in top if h != a],
            markets=[
                {"key": "ou55", "label": "Over/under 5.5 goals", "selections": [
                    {"label": "Over 5.5", "probability": over}, {"label": "Under 5.5", "probability": under}]},
                {"key": "ou65", "label": "Over/under 6.5 goals", "selections": [
                    {"label": "Over 6.5", "probability": over6}, {"label": "Under 6.5", "probability": under6}]},
                {"key": "btts", "label": "Both teams to score", "selections": [
                    {"label": "Yes", "probability": yes}, {"label": "No", "probability": no}]},
            ],
            score_matrix=matrix_payload(matrix),
            ratings={
                "home": {"name": home_row.name, "attack": round(self.model.attack.get(home_row.name, 0), 3), "defense": round(self.model.defense.get(home_row.name, 0), 3)},
                "away": {"name": away_row.name, "attack": round(self.model.attack.get(away_row.name, 0), 3), "defense": round(self.model.defense.get(away_row.name, 0), 3)},
            },
            analysis={
                "summary": f"{likely_line(leader, key, prob)} The most likely final score is {top[0][0]}–{top[0][1]} ({pct(top[0][2])}), with expected goals {gh:.2f}–{ga:.2f}.",
                "form": self._form(home_row.name, away_row.name),
                "head_to_head": self._h2h(home_row.name, away_row.name),
                "key_factors": [
                    "Goal rates use a 160-day half-life, so this season dominates.",
                    "Regulation ties are not in the final-score file: overtime and shootouts produce a winner, often by one goal.",
                    "No bookmaker price is blended for hockey.",
                ],
                "confidence_note": "Shootout goals are not separated from played goals in this file, so treat one-goal scorelines with extra caution.",
            },
            data_through=self.data_through,
        )

    def _form(self, home: str, away: str) -> str:
        def one(team: str) -> str:
            rows = [m for m in self.matches if m["home"] == team or m["away"] == team][-5:]
            letters = []
            for match in rows:
                scored, conceded = (match["hg"], match["ag"]) if match["home"] == team else (match["ag"], match["hg"])
                letters.append("W" if scored > conceded else "L")
            return " ".join(letters) or "no games"
        return f"{home}: {one(home)} (most recent last). {away}: {one(away)}."

    def _h2h(self, home: str, away: str) -> str:
        rows = [m for m in self.matches if {m["home"], m["away"]} == {home, away}][-5:]
        if not rows:
            return "No head-to-head in this sample."
        last = rows[-1]
        return f"Last {len(rows)} meetings in the file. Latest: {last['home']} {last['hg']}–{last['ag']} {last['away']} on {last['date'].isoformat()}."
