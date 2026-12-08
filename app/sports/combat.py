"""Boxing and MMA from Wikipedia records, plus ESPN cards when a bout is listed.

Records do not include opponent quality. Confidence is capped and the copy says so.
"""

from __future__ import annotations

import logging
import re
from datetime import date

from app.data.espn import event_state, iter_competitions, scoreboard, side_name
from app.data.wiki import fighter_record
from app.errors import PredictError
from app.models.records import FighterRecord, predict_bout
from app.sports.common import Fixture, confidence_payload, likely_line, pct, prediction_payload

log = logging.getLogger("rdk.combat")


def _from_summary(name: str, summary: str) -> FighterRecord | None:
    nums = [int(n) for n in re.findall(r"\d+", summary or "")]
    if len(nums) < 2:
        return None
    return FighterRecord(name, nums[0], nums[1], nums[2] if len(nums) > 2 else 0, source="ESPN bout listing")


class _Combat:
    id = ""
    name = ""
    description = ""
    espn_sport = ""
    espn_league = ""
    sport_key = "boxing"

    def __init__(self) -> None:
        self.fixtures: list[Fixture] = []
        self.by_id: dict[str, Fixture] = {}
        self.available = True
        self.error = None

    def load(self) -> None:
        try:
            payload = scoreboard(self.espn_sport, self.espn_league, max_age_hours=6)
            fixtures = []
            for event, comp in iter_competitions(payload):
                state = event_state(comp, event)
                if state not in {"pre", "in"}:
                    continue
                sides = list(comp.get("competitors") or [])
                if len(sides) < 2:
                    continue
                names = [side_name(side) or "Unknown" for side in sides[:2]]
                records = []
                for side in sides[:2]:
                    summary = ""
                    for rec in side.get("records") or []:
                        if rec.get("type") == "total" or rec.get("name") == "overall":
                            summary = rec.get("summary") or ""
                    records.append(summary)
                rounds = ((comp.get("format") or {}).get("regulation") or {}).get("periods")
                fixture = Fixture(
                    id=f"{self.id}_{comp.get('id') or event.get('id')}",
                    sport=self.id,
                    competition_id=self.espn_league,
                    competition_name=event.get("name") or self.name,
                    start_time=comp.get("date") or event.get("date"),
                    home=names[0],
                    away=names[1],
                    status="live" if state == "in" else "scheduled",
                    extra={"records": records, "rounds": rounds},
                )
                fixtures.append(fixture)
            self.fixtures = fixtures
            self.by_id = {f.id: f for f in fixtures}
            log.info("%s card fixtures: %s", self.id, len(fixtures))
        except Exception as exc:
            self.available = True
            self.error = None
            log.info("%s fixtures unavailable: %s", self.id, exc)

    def describe(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description, "participant": "fighter",
            "available": True, "error": self.error,
            "model": "Smoothed record comparison. Not a market price.",
            "data_through": date.today().isoformat(),
            "competitions": [{"id": self.espn_league, "name": self.name, "matches": len(self.fixtures)}],
        }

    def competitions(self) -> list[dict]:
        return [{"id": self.espn_league, "name": self.name, "matches": None}]

    def fixtures_public(self, competition: str | None, days: int) -> list[dict]:
        return [f.public() for f in self.fixtures]

    def suggest(self, query: str, competition: str | None, limit: int) -> list[dict]:
        query_l = (query or "").lower()
        rows = []
        for fixture in self.fixtures:
            for name in (fixture.home, fixture.away):
                if query_l and query_l not in name.lower():
                    continue
                rows.append({"name": name, "competition_id": self.id, "competition_name": fixture.competition_name, "extra": None})
        return rows[:limit]

    def _lookup(self, name: str, summary: str | None) -> FighterRecord:
        try:
            return fighter_record(name, sport=self.sport_key)
        except Exception as exc:
            fallback = _from_summary(name, summary or "")
            if fallback:
                return fallback
            raise PredictError(str(exc), status=404) from exc

    def predict(self, *, home: str | None = None, away: str | None = None, fixture_id: str | None = None, **_ignored) -> dict:
        summaries = [None, None]
        start = None
        comp_name = self.name
        if fixture_id:
            fixture = self.by_id.get(fixture_id)
            if not fixture:
                raise PredictError("Fixture not found.", status=404)
            home, away = fixture.home, fixture.away
            summaries = list(fixture.extra.get("records") or [None, None])
            start = fixture.start_time
            comp_name = fixture.competition_name
        if not home or not away:
            raise PredictError("Name both fighters.")
        left = self._lookup(home, summaries[0] if summaries else None)
        right = self._lookup(away, summaries[1] if len(summaries) > 1 else None)
        bout = predict_bout(left, right, sport=self.sport_key)
        methods = bout["methods"]
        if self.sport_key == "boxing":
            method_market = [
                {"label": f"{left.name} by KO/TKO", "probability": methods["a_ko"]},
                {"label": f"{left.name} by decision", "probability": methods["a_dec"]},
                {"label": f"{right.name} by KO/TKO", "probability": methods["b_ko"]},
                {"label": f"{right.name} by decision", "probability": methods["b_dec"]},
                {"label": "Draw", "probability": methods["draw"]},
            ]
        else:
            method_market = [
                {"label": f"{left.name} by KO/TKO", "probability": methods["a_ko"]},
                {"label": f"{left.name} by submission", "probability": methods["a_sub"]},
                {"label": f"{left.name} by decision", "probability": methods["a_dec"]},
                {"label": f"{right.name} by KO/TKO", "probability": methods["b_ko"]},
                {"label": f"{right.name} by submission", "probability": methods["b_sub"]},
                {"label": f"{right.name} by decision", "probability": methods["b_dec"]},
                {"label": "Draw", "probability": methods["draw"]},
            ]
        rounds = bout["rounds"]
        p_a, p_b = bout["p_a"], bout["p_b"]
        leader = left.name if p_a >= p_b else right.name
        leader_p = max(p_a, p_b)
        record_line = (
            f"{left.name} {left.wins}-{left.losses}-{left.draws}"
            + (f", {left.kos} KO" if left.kos is not None else "")
            + f"; {right.name} {right.wins}-{right.losses}-{right.draws}"
            + (f", {right.kos} KO" if right.kos is not None else "")
            + f". Sources: {left.source}, {right.source}."
        )
        return prediction_payload(
            sport=self.id, sport_name=self.name, competition_id=self.id, competition_name=comp_name,
            fixture_id=fixture_id, start_time=start, home=left.name, away=right.name,
            model="Record comparison (Wikipedia / listed record). Low confidence by design.",
            confidence=confidence_payload(
                bout["confidence"],
                "Low confidence. A win-loss record does not say who the wins came against, when the fighter last competed, or how they match up stylistically.",
            ),
            outcomes=[
                {"key": "home", "label": left.name, "probability": p_a},
                {"key": "draw", "label": "Draw", "probability": bout["p_draw"]},
                {"key": "away", "label": right.name, "probability": p_b},
            ],
            most_likely_scores=[],
            markets=[
                {"key": "method", "label": "Method (rough split of the win probability)", "selections": method_market},
                {"key": "when", "label": "When it might end (illustrative, not calibrated)", "selections": [
                    {"label": "Early", "probability": rounds["early"]},
                    {"label": "Middle", "probability": rounds["mid"]},
                    {"label": "Late", "probability": rounds["late"]},
                    {"label": "Goes to the scorecards", "probability": rounds["distance"]},
                ]},
            ],
            ratings={
                "home": {"name": left.name, "note": f"{left.wins}-{left.losses}-{left.draws}"},
                "away": {"name": right.name, "note": f"{right.wins}-{right.losses}-{right.draws}"},
            },
            analysis={
                "summary": (
                    f"{likely_line(leader, 'home' if leader == left.name else 'away', leader_p, person=True)} "
                    f"{record_line} Method and round splits are only a sketch from knockout"
                    f"{' and submission' if self.sport_key == 'mma' else ''} rates."
                ),
                "form": record_line,
                "head_to_head": "Head-to-head is not in the encyclopaedia record used here. If these two have fought, that result is not modelled separately.",
                "key_factors": [
                    f"Strength is mainly log((wins+2)/(losses+2)), with a small finish-rate tilt.",
                    bout["reach_note"] or "Reach and age are used only when both pages state them, and only as a small nudge.",
                    "There is no bookmaker blend. Boxing and MMA prices in this app are not market prices.",
                ],
                "confidence_note": "Do not treat the method or round percentages as sharp. They are labelled illustrative because the public record is thin.",
            },
            market_used=False,
            data_through=date.today().isoformat(),
            warnings=bout["warnings"] + [
                "Opponent quality, inactivity and catchweights are not in this data.",
            ],
        )


class Boxing(_Combat):
    id = "boxing"
    name = "Boxing"
    description = "Named fighters from Wikipedia infoboxes. Upcoming cards are Wikipedia bout pages. BoxRec is not scraped, and ESPN's scoreboard does not list boxing."
    espn_sport = "boxing"
    espn_league = "boxing"
    sport_key = "boxing"

    def load(self) -> None:
        # ESPN answers /sports/boxing/boxing/scoreboard with 400. The card list
        # comes from Wikipedia instead. A failure here leaves named-fighter
        # predictions working; they do not read this list.
        try:
            from app.data.boxing_schedule import upcoming_bouts

            fixtures = []
            for bout in upcoming_bouts():
                slug = re.sub(r"[^a-z0-9]+", "-", bout["page"].lower()).strip("-")[:80] or "bout"
                place = bout["location"] or "Professional boxing"
                fixture = Fixture(
                    id=f"boxing_{slug}",
                    sport=self.id,
                    competition_id="pro",
                    competition_name=place,
                    start_time=bout["date"],
                    home=bout["fighter1"],
                    away=bout["fighter2"],
                    status="scheduled",
                    extra={"records": [bout["record1"], bout["record2"]], "page": bout["page"]},
                )
                fixtures.append(fixture)
            self.fixtures = fixtures
            self.by_id = {fixture.id: fixture for fixture in fixtures}
            self.available = True
            self.error = None
            log.info("boxing card fixtures: %s", len(fixtures))
        except Exception as exc:
            self.fixtures = []
            self.by_id = {}
            self.available = True
            self.error = None
            log.info("boxing fixtures unavailable: %s", exc)


class MMA(_Combat):
    id = "mma"
    name = "MMA"
    description = "UFC cards from ESPN's public scoreboard, with Wikipedia records for the method split. Confidence stays low."
    espn_sport = "mma"
    espn_league = "ufc"
    sport_key = "mma"
