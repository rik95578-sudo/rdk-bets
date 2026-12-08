"""MLB. Runs are modelled as Poisson, then tied scorelines are removed because games play on."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from app.config import settings
from app.data.espn import event_state, side_name, side_score
from app.errors import PredictError
from app.models.goals import expected_goals, fit_goals, goal_matrix, outcome_probs, over_under, remove_ties, top_scorelines
from app.naming import NameIndex
from app.sports.common import Fixture, confidence_payload, likely_line, matrix_payload, pct, prediction_payload
from app.store import cache_path, cached_json

log = logging.getLogger("rdk.baseball")

ALIASES = {
    "yanks": "new york yankees", "yankees": "new york yankees",
    "mets": "new york mets", "sox": "boston red sox",
    "red sox": "boston red sox", "dodgers": "los angeles dodgers",
    "giants": "san francisco giants", "cubs": "chicago cubs",
    "white sox": "chicago white sox", "cards": "st louis cardinals",
    "cardinals": "st louis cardinals",
}


class Baseball:
    id = "baseball"
    name = "Baseball"
    description = "MLB regular-season and playoff games from the public ESPN schedule. December is the off-season, so upcoming fixtures may be empty."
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
            teams = self._teams()
            jobs = [(team["id"], team["displayName"], season) for team in teams for season in (2023, 2024, 2025, 2026)]
            games: dict[str, dict] = {}
            with ThreadPoolExecutor(max_workers=8) as pool:
                for payload, team_name, season in pool.map(self._schedule, jobs):
                    if not payload:
                        continue
                    for event in payload.get("events") or []:
                        name = event.get("name") or ""
                        if "All-Star" in name or "Home Run Derby" in name:
                            continue
                        comp = (event.get("competitions") or [None])[0]
                        if not comp:
                            continue
                        home = away = None
                        hs = as_ = None
                        for side in comp.get("competitors") or []:
                            if side.get("homeAway") == "home":
                                home, hs = side_name(side), side_score(side)
                            elif side.get("homeAway") == "away":
                                away, as_ = side_name(side), side_score(side)
                        if not home or not away:
                            continue
                        state = event_state(comp, event)
                        start = comp.get("date") or event.get("date") or ""
                        day = start[:10]
                        final = state == "post" and hs is not None and as_ is not None
                        games[str(event.get("id") or f"{day}-{home}")] = {
                            "date": date.fromisoformat(day) if day else date(season, 4, 1),
                            "home": home, "away": away,
                            "hg": int(hs) if final else None,
                            "ag": int(as_) if final else None,
                            "start": start, "neutral": bool(comp.get("neutralSite")),
                            "id": str(event.get("id") or day),
                        }
            played = [g for g in games.values() if g["hg"] is not None]
            played.sort(key=lambda g: g["date"])
            if len(played) < 300:
                raise RuntimeError("not enough MLB results")
            self.matches = played
            self.data_through = played[-1]["date"].isoformat()
            self.model = fit_goals(
                [(g["date"], g["home"], g["away"], g["hg"], g["ag"]) for g in played],
                half_life_days=120,
                joint_mle=len({g["home"] for g in played}) <= 36,
            )
            for team in {g["home"] for g in games.values()} | {g["away"] for g in games.values()}:
                self.index.add(team, competition_id="mlb", competition_name="MLB")
            today = date.today().isoformat()
            fixtures = []
            for game in games.values():
                if game["hg"] is not None or game["date"].isoformat() < today:
                    continue
                fixtures.append(Fixture(
                    id=f"mlb_{game['id']}", sport=self.id, competition_id="mlb", competition_name="MLB",
                    start_time=game["start"], home=game["home"], away=game["away"],
                ))
            self.fixtures = sorted(fixtures, key=lambda f: f.start_time or "")[:40]
            self.by_id = {f.id: f for f in self.fixtures}
            log.info("baseball ready: %s games through %s", len(played), self.data_through)
        except Exception as exc:
            self.available = False
            self.error = str(exc)
            log.exception("baseball load failed")

    def _teams(self) -> list[dict]:
        url = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/teams"
        payload = cached_json(url, cache_path("mlb", "teams.json"), max_age_hours=48, timeout=30)
        teams = payload["sports"][0]["leagues"][0]["teams"]
        return [row["team"] for row in teams]

    def _schedule(self, job: tuple[str, str, int]):
        team_id, _name, season = job
        url = f"https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/teams/{team_id}/schedule?season={season}"
        path = cache_path("mlb", f"schedule_{team_id}_{season}.json")
        try:
            return cached_json(url, path, max_age_hours=settings.refresh_hours * 2, timeout=30), _name, season
        except Exception as exc:
            log.info("mlb schedule %s %s failed: %s", team_id, season, exc)
            return None, _name, season

    def describe(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description, "participant": "team",
            "available": self.available, "error": self.error, "data_through": self.data_through,
            "model": "Maher/Dixon-Coles runs, tied scores removed",
            "competitions": [{"id": "mlb", "name": "MLB", "matches": len(self.matches)}],
        }

    def competitions(self) -> list[dict]:
        return [{"id": "mlb", "name": "MLB", "matches": len(self.matches)}]

    def fixtures_public(self, competition: str | None, days: int) -> list[dict]:
        until = (date.today() + timedelta(days=max(1, min(days, 40)))).isoformat()
        return [f.public() for f in self.fixtures if (f.start_time or "")[:10] <= until]

    def suggest(self, query: str, competition: str | None, limit: int) -> list[dict]:
        return self.index.suggest(query, None, limit)

    def predict(self, *, home: str | None = None, away: str | None = None, fixture_id: str | None = None, **_ignored) -> dict:
        if not self.available or self.model is None:
            raise PredictError(self.error or "MLB data is not loaded.", status=503)
        start = fixture_id_out = None
        if fixture_id:
            fixture = self.by_id.get(fixture_id)
            if not fixture:
                raise PredictError("Fixture not found.", status=404)
            home_row, away_row = self.index.resolve(fixture.home), self.index.resolve(fixture.away)
            start, fixture_id_out = fixture.start_time, fixture.id
        else:
            home_row, away_row = self.index.resolve(home or ""), self.index.resolve(away or "")
            if home_row.name == away_row.name:
                raise PredictError("Pick two different teams.")
        lam_h, lam_a = self.model.lambdas(home_row.name, away_row.name)
        matrix = remove_ties(goal_matrix(lam_h, lam_a, self.model.rho, max_goals=12))
        home_p, _, away_p = outcome_probs(matrix)
        if home_p + away_p <= 0:
            home_p = away_p = 0.5
        else:
            scale = home_p + away_p
            home_p, away_p = home_p / scale, away_p / scale
        gh, ga = expected_goals(matrix)
        top = [row for row in top_scorelines(matrix, 8) if row[0] != row[1]][:5]
        over, under = over_under(matrix, 7.5)
        over8, under8 = over_under(matrix, 8.5)
        leader, key, prob = (home_row.name, "home", home_p) if home_p >= away_p else (away_row.name, "away", away_p)
        return prediction_payload(
            sport=self.id, sport_name=self.name, competition_id="mlb", competition_name="MLB",
            fixture_id=fixture_id_out, start_time=start, home=home_row.name, away=away_row.name,
            model=self.model.method + " (extra innings mean no ties)",
            confidence=confidence_payload(0.52, "Medium confidence on the winner. Exact run lines are much less certain, and December has no live odds in this feed."),
            outcomes=[
                {"key": "home", "label": home_row.name, "probability": home_p},
                {"key": "away", "label": away_row.name, "probability": away_p},
            ],
            expected={"label": "Expected runs", "home": round(gh, 2), "away": round(ga, 2)},
            most_likely_scores=[{"label": f"{h}–{a}", "probability": p} for h, a, p in top],
            markets=[
                {"key": "ou75", "label": "Over/under 7.5 runs", "selections": [
                    {"label": "Over 7.5", "probability": over}, {"label": "Under 7.5", "probability": under}]},
                {"key": "ou85", "label": "Over/under 8.5 runs", "selections": [
                    {"label": "Over 8.5", "probability": over8}, {"label": "Under 8.5", "probability": under8}]},
            ],
            score_matrix=matrix_payload(matrix),
            analysis={
                "summary": f"{likely_line(leader, key, prob)} Expected runs are {gh:.1f}–{ga:.1f}. The most likely scoreline is {top[0][0]}–{top[0][1]} ({pct(top[0][2])}).",
                "form": "Recent form is in the attack and defence ratings, which decay with a 120-day half-life.",
                "head_to_head": self._h2h(home_row.name, away_row.name),
                "key_factors": [
                    "Runs are treated as Poisson, with the Dixon-Coles low-score correction estimated from the fit.",
                    "Tied scorelines are removed because MLB plays extra innings.",
                    "No market price is required or blended.",
                ],
                "confidence_note": "A full season is a large sample, but a single game's exact score is still a wide distribution.",
            },
            data_through=self.data_through,
        )

    def _h2h(self, home: str, away: str) -> str:
        rows = [m for m in self.matches if {m["home"], m["away"]} == {home, away}][-5:]
        if not rows:
            return "No head-to-head in the loaded seasons."
        last = rows[-1]
        return f"Last {len(rows)} meetings. Latest: {last['home']} {last['hg']}–{last['ag']} {last['away']} on {last['date'].isoformat()}."
