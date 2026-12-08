"""International and IPL cricket from Cricsheet match files. Win probability is an Elo rating per format."""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import date

from app.errors import PredictError
from app.models.elo import EloTable
from app.naming import NameIndex
from app.sports.common import confidence_payload, likely_line, prediction_payload
from app.store import cache_path, cached_bytes, is_zip_bytes

log = logging.getLogger("rdk.cricket")

# Official Cricsheet files. www is only a fallback if the apex host returns an error page.
_ZIPS = {
    "t20": ("t20s_male_json.zip", "https://cricsheet.org/downloads/t20s_male_json.zip", "https://www.cricsheet.org/downloads/t20s_male_json.zip"),
    "odi": ("odis_male_json.zip", "https://cricsheet.org/downloads/odis_male_json.zip", "https://www.cricsheet.org/downloads/odis_male_json.zip"),
    "test": ("tests_male_json.zip", "https://cricsheet.org/downloads/tests_male_json.zip", "https://www.cricsheet.org/downloads/tests_male_json.zip"),
    # The downloads page lists ipl_json.zip as the IPL JSON file. ipl_male_json.zip
    # is the same archive under the "men" column, but some responses are a short
    # HTML page, so it is only a fallback after the canonical name.
    "ipl": (
        "ipl_json.zip",
        "https://cricsheet.org/downloads/ipl_json.zip",
        "https://www.cricsheet.org/downloads/ipl_json.zip",
        "https://cricsheet.org/downloads/ipl_male_json.zip",
        "https://www.cricsheet.org/downloads/ipl_male_json.zip",
    ),
}
NAMES = {"t20": "Men's T20 internationals", "odi": "Men's ODIs", "test": "Men's Tests", "ipl": "Indian Premier League"}


def _winner(info: dict) -> tuple[str | None, str]:
    outcome = info.get("outcome") or {}
    if outcome.get("winner"):
        return outcome["winner"], "win"
    result = (outcome.get("result") or "").lower()
    if "tie" in result:
        return None, "tie"
    if "draw" in result:
        return None, "draw"
    if "no result" in result or result == "nr":
        return None, "no result"
    return None, result or "unknown"


class Cricket:
    id = "cricket"
    name = "Cricket"
    description = "Men's Tests, ODIs, T20 internationals and the IPL, from Cricsheet. Ratings are format-specific Elo. Home advantage is not applied, because the files do not mark home teams reliably."
    participant = "team"

    def __init__(self) -> None:
        self.tables = {fmt: EloTable(k=24, home_adv=0) for fmt in _ZIPS}
        self.matches: dict[str, list] = {fmt: [] for fmt in _ZIPS}
        self.draw_rate = {fmt: 0.0 for fmt in _ZIPS}
        self.index = NameIndex()
        self.available = True
        self.error = None
        self.data_through = None

    def load(self) -> None:
        try:
            summary_path = cache_path("cricket", "summary.json")
            fresh = summary_path.exists() and (date.today() - date.fromtimestamp(summary_path.stat().st_mtime)).days < 3
            if fresh:
                try:
                    bundled = json.loads(summary_path.read_text())
                except json.JSONDecodeError:
                    bundled = None
            else:
                bundled = None
            if not bundled or not any(bundled.get(fmt) for fmt in _ZIPS):
                bundled = self._parse_all()
                if any(bundled.values()):
                    summary_path.write_text(json.dumps(bundled))
            for fmt, rows in bundled.items():
                rows = sorted(rows, key=lambda r: r["date"])
                self.matches[fmt] = rows
                decisive = [r for r in rows if r["result"] in {"win", "tie", "draw"}]
                if not decisive:
                    continue
                draws = sum(1 for r in decisive if r["result"] == "draw")
                ties = sum(1 for r in decisive if r["result"] == "tie")
                self.draw_rate[fmt] = draws / len(decisive)
                tie_rate = ties / len(decisive)
                table = self.tables[fmt]
                for row in rows:
                    if row["result"] == "win" and row.get("winner") in row["teams"]:
                        winner = row["winner"]
                        loser = row["teams"][0] if row["teams"][1] == winner else row["teams"][1]
                        table.update(winner, loser, 1, 0, when=row["date"])
                    elif row["result"] in {"tie", "draw"}:
                        table.update(row["teams"][0], row["teams"][1], 1, 1, when=row["date"])
                self.draw_rate[fmt] = draws / len(decisive)
                self.tables[fmt].tie_rate = tie_rate  # type: ignore[attr-defined]
                for team in {t for row in rows for t in row["teams"]}:
                    self.index.add(team, competition_id=fmt, competition_name=NAMES[fmt], extra="active")
            dates = [r["date"] for rows in self.matches.values() for r in rows]
            self.data_through = max(dates) if dates else None
            if not dates:
                raise RuntimeError("Cricsheet files did not yield matches")
            log.info("cricket ready through %s", self.data_through)
        except Exception as exc:
            self.available = False
            self.error = str(exc)
            log.exception("cricket load failed")

    def _download_zip(self, filename: str, urls: tuple[str, ...]) -> bytes:
        path = cache_path("cricket", filename)
        errors: list[str] = []
        for url in urls:
            try:
                return cached_bytes(url, path, max_age_hours=24 * 7, timeout=120, validator=is_zip_bytes)
            except Exception as exc:
                errors.append(f"{url}: {exc}")
                log.warning("cricket download failed for %s: %s", url, exc)
        raise RuntimeError("; ".join(errors))

    def _parse_all(self) -> dict:
        found: dict[str, list] = {fmt: [] for fmt in _ZIPS}
        failures: list[str] = []
        for fmt, (filename, *urls) in _ZIPS.items():
            try:
                raw = self._download_zip(filename, tuple(urls))
            except Exception as exc:
                failures.append(f"{fmt}: {exc}")
                continue
            try:
                found[fmt] = self._matches_from_zip(fmt, raw)
            except zipfile.BadZipFile as exc:
                cache_path("cricket", filename).unlink(missing_ok=True)
                failures.append(f"{fmt}: {exc}")
                continue
            log.info("cricket %s matches %s", fmt, len(found[fmt]))
        if not any(found.values()):
            raise RuntimeError("Cricsheet downloads failed. " + " | ".join(failures))
        if failures:
            self.error = "Some cricket competitions could not be downloaded. The rest are still available."
            log.warning("cricket partial load: %s", " | ".join(failures))
        return found

    def _matches_from_zip(self, fmt: str, raw: bytes) -> list[dict]:
        rows: list[dict] = []
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for name in archive.namelist():
                if not name.endswith(".json"):
                    continue
                try:
                    info = json.loads(archive.read(name)).get("info") or {}
                except (json.JSONDecodeError, KeyError):
                    continue
                teams = info.get("teams") or []
                dates = info.get("dates") or []
                if len(teams) != 2 or not dates:
                    continue
                event = ((info.get("event") or {}).get("name")) or ""
                if fmt != "ipl" and "Indian Premier League" in event:
                    continue
                winner, result = _winner(info)
                if result == "unknown":
                    continue
                rows.append({"date": dates[0], "teams": teams, "winner": winner, "result": result, "event": event})
        return rows

    def describe(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description, "participant": "team",
            "available": self.available, "error": self.error, "data_through": self.data_through,
            "model": "Elo by format. Test draws use the historical draw rate.",
            "competitions": self.competitions(),
        }

    def competitions(self) -> list[dict]:
        return [{"id": fmt, "name": NAMES[fmt], "matches": len(self.matches.get(fmt, []))} for fmt in _ZIPS]

    def fixtures_public(self, competition: str | None, days: int) -> list[dict]:
        return []

    def suggest(self, query: str, competition: str | None, limit: int) -> list[dict]:
        return self.index.suggest(query, competition, limit)

    def predict(self, *, home: str | None = None, away: str | None = None, competition: str | None = None, **_ignored) -> dict:
        if not self.available:
            raise PredictError(self.error or "Cricket data is not loaded.", status=503)
        comp = competition or "t20"
        if comp not in self.tables:
            raise PredictError("Choose a cricket competition: t20, odi, test or ipl.", status=400)
        a = self.index.resolve(home or "", comp)
        b = self.index.resolve(away or "", comp)
        if a.competition_id != comp:
            a = self.index.resolve(home or "", comp)
        if a.name == b.name:
            raise PredictError("Pick two different sides.")
        table = self.tables[comp]
        p = table.expect(a.name, b.name)
        draw = self.draw_rate.get(comp, 0.0) if comp == "test" else 0.0
        tie = getattr(table, "tie_rate", 0.0)
        tie = min(0.03, tie)
        rest = max(0.0, 1 - draw - tie)
        p_a, p_b = rest * p, rest * (1 - p)
        outcomes = [
            {"key": "home", "label": a.name, "probability": p_a},
            {"key": "away", "label": b.name, "probability": p_b},
        ]
        if draw > 0.01:
            outcomes.insert(1, {"key": "draw", "label": "Draw", "probability": draw})
        if tie > 0.004:
            outcomes.append({"key": "tie", "label": "Tie", "probability": tie})
        leader = a.name if p_a >= p_b else b.name
        samples = (table.played.get(a.name, 0), table.played.get(b.name, 0))
        conf = 0.4 + (0.15 if min(samples) >= 20 else 0) - (0.12 if min(samples) < 8 else 0)
        if comp == "test":
            conf -= 0.05
        return prediction_payload(
            sport=self.id, sport_name=self.name, competition_id=comp, competition_name=NAMES[comp],
            home=a.name, away=b.name, model=f"Elo ({NAMES[comp]}), no home advantage",
            confidence=confidence_payload(max(0.22, min(0.7, conf)), "Confidence follows how many matches in this format each side has. Venue is not modelled."),
            outcomes=outcomes,
            analysis={
                "summary": f"{likely_line(leader, 'home' if leader == a.name else 'away', max(p_a, p_b))} Format: {NAMES[comp]}.",
                "form": f"{a.name}: {table.form(a.name)} {b.name}: {table.form(b.name)}",
                "head_to_head": self._h2h(comp, a.name, b.name),
                "key_factors": [
                    "Each format has its own Elo. Test form is not used to price a T20.",
                    "Home advantage is left out. Cricsheet does not consistently mark the home side.",
                    "Test draws use the historical draw rate in the file; the Elo splits what remains.",
                ],
                "confidence_note": "There is no ball-by-ball projection and no market blend.",
            },
            data_through=self.data_through,
        )

    def _h2h(self, fmt: str, a: str, b: str) -> str:
        rows = [m for m in self.matches[fmt] if set(m["teams"]) == {a, b} and m["result"] == "win"][-8:]
        if not rows:
            return "No decisive head-to-head in this format."
        wins = sum(1 for m in rows if m["winner"] == a)
        return f"Last {len(rows)} decisive matches: {a} {wins}, {b} {len(rows) - wins}."
