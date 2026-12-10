"""Association football. Dixon-Coles, with a market blend when free odds exist."""

from __future__ import annotations

import csv
import io
import json
import logging
import math
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta

from app.config import settings
from app.data.clubelo import ClubElo, elo_to_lambdas
from app.data.espn import calendar_days, event_state, iter_competitions, scoreboard, side_name, side_score
from app.errors import PredictError
from app.models.goals import (
    both_teams_score,
    blend_market,
    expected_goals,
    fit_goals,
    goal_matrix,
    outcome_probs,
    over_under,
    top_scorelines,
)
from app.models.metrics import devig
from app.naming import Candidate, NameIndex, norm
from app.sports.common import (
    Fixture,
    confidence_payload,
    likely_line,
    matrix_payload,
    pct,
    prediction_payload,
)
from app.store import cache_path, cached_bytes

log = logging.getLogger("rdk.football")

LEAGUES = {
    "E0": "Premier League",
    "E1": "Championship",
    "E2": "League One",
    "E3": "League Two",
    "EC": "National League",
    "SC0": "Scottish Premiership",
    "SC1": "Scottish Championship",
    "SC2": "Scottish League One",
    "SC3": "Scottish League Two",
    "D1": "Bundesliga",
    "D2": "2. Bundesliga",
    "I1": "Serie A",
    "I2": "Serie B",
    "SP1": "La Liga",
    "SP2": "La Liga 2",
    "F1": "Ligue 1",
    "F2": "Ligue 2",
    "N1": "Eredivisie",
    "B1": "Belgian Pro League",
    "P1": "Primeira Liga",
    "T1": "Süper Lig",
    "G1": "Super League Greece",
}

# Log-goal prior used only when two clubs are not in the same fitted league.
LEAGUE_QUALITY = {
    "E0": 0.32, "SP1": 0.28, "D1": 0.27, "I1": 0.26, "F1": 0.20,
    "P1": 0.12, "N1": 0.10, "B1": 0.08, "T1": 0.08, "SC0": 0.06, "G1": 0.05,
    "E1": 0.00, "D2": -0.02, "I2": -0.02, "SP2": -0.04, "F2": -0.05,
    "SC1": -0.08, "E2": -0.16, "SC2": -0.22, "E3": -0.28, "SC3": -0.34, "EC": -0.40,
}

ESPN_LEAGUES = [
    ("eng.1", "E0"), ("eng.2", "E1"), ("eng.3", "E2"),
    ("esp.1", "SP1"), ("ger.1", "D1"), ("ita.1", "I1"), ("fra.1", "F1"),
    ("ned.1", "N1"), ("por.1", "P1"), ("sco.1", "SC0"), ("bel.1", "B1"), ("tur.1", "T1"),
]

# ESPN league slug, our id, picker name, short badge.
EUROPE = (
    ("uefa.champions", "UCL", "Champions League", "UCL"),
    ("uefa.europa", "UEL", "Europa League", "UEL"),
    ("uefa.europa.conf", "UECL", "Conference League", "UECL"),
)
EUROPE_BY_ID = {code: (slug, name, badge) for slug, code, name, badge in EUROPE}

SEASONS = ["2122", "2223", "2324", "2425", "2526", "2627"]

ALIASES = {
    "manchester city": "man city",
    "manchester united": "man united",
    "man utd": "man united",
    "nottingham forest": "nottm forest",
    "tottenham hotspur": "tottenham",
    "spurs": "tottenham",
    "wolverhampton wanderers": "wolves",
    "wolverhampton": "wolves",
    "west ham united": "west ham",
    "brighton and hove albion": "brighton",
    "brighton hove albion": "brighton",
    "newcastle united": "newcastle",
    "leicester city": "leicester",
    "leeds united": "leeds",
    "ipswich town": "ipswich",
    "coventry city": "coventry",
    "hull city": "hull",
    "afc bournemouth": "bournemouth",
    "bayern munchen": "bayern munich",
    "borussia dortmund": "dortmund",
    "eintracht frankfurt": "ein frankfurt",
    "borussia monchengladbach": "mgladbach",
    "borussia mgladbach": "mgladbach",
    "monchengladbach": "mgladbach",
    "bayer leverkusen": "leverkusen",
    "rb leipzig": "rb leipzig",
    "rasenballsport leipzig": "rb leipzig",
    "fc koln": "koln",
    "fc cologne": "koln",
    "1 fc koln": "koln",
    "cologne": "koln",
    "atletico madrid": "ath madrid",
    "atletico de madrid": "ath madrid",
    "athletic bilbao": "ath bilbao",
    "athletic club": "ath bilbao",
    "real sociedad": "sociedad",
    "real betis": "betis",
    "celta vigo": "celta",
    "rc celta": "celta",
    "rayo vallecano": "vallecano",
    "espanyol": "espanol",
    "rcd espanyol": "espanol",
    "deportivo la coruna": "la coruna",
    "racing santander": "santander",
    "inter milan": "inter",
    "internazionale": "inter",
    "ac milan": "milan",
    "as roma": "roma",
    "paris saint germain": "paris sg",
    "paris sg": "paris sg",
    "psg": "paris sg",
    "paris fc": "paris",
    "olympique de marseille": "marseille",
    "olympique marseille": "marseille",
    "olympique lyonnais": "lyon",
    "olympique lyon": "lyon",
    "as monaco": "monaco",
    "stade rennais": "rennes",
    "racing club de lens": "lens",
    "ajax amsterdam": "ajax",
    "psv eindhoven": "psv",
    "sporting cp": "sp lisbon",
    "sporting lisbon": "sp lisbon",
    "sl benfica": "benfica",
    "fc porto": "porto",
    "sheffield united": "sheff utd",
    "sheffield wednesday": "sheff wed",
    "west bromwich albion": "west brom",
    "queens park rangers": "qpr",
    "norwich city": "norwich",
    "stoke city": "stoke",
    "swansea city": "swansea",
    "cardiff city": "cardiff",
    "preston north end": "preston",
    "plymouth argyle": "plymouth",
    "derby county": "derby",
    "birmingham city": "birmingham",
    "sv elversberg": "elversberg",
    "fc schalke 04": "schalke 04",
    "schalke": "schalke 04",
}


def _parse_date(value: str) -> date | None:
    value = (value or "").strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _odds(row: dict) -> tuple[float, float, float] | None:
    for home, draw, away in (
        ("AvgH", "AvgD", "AvgA"),
        ("B365H", "B365D", "B365A"),
        ("PSH", "PSD", "PSA"),
        ("BWH", "BWD", "BWA"),
    ):
        try:
            values = (float(row[home]), float(row[draw]), float(row[away]))
        except (KeyError, TypeError, ValueError):
            continue
        if all(v > 1.01 for v in values):
            return values
    return None


def _ou_odds(row: dict) -> tuple[float, float] | None:
    for over, under in (("Avg>2.5", "Avg<2.5"), ("B365>2.5", "B365<2.5"), ("P>2.5", "P<2.5")):
        try:
            values = (float(row[over]), float(row[under]))
        except (KeyError, TypeError, ValueError):
            continue
        if all(v > 1.01 for v in values):
            return values
    return None


def _close_odds(row: dict) -> tuple[float, float, float] | None:
    for cols in (("AvgCH", "AvgCD", "AvgCA"), ("PSCH", "PSCD", "PSCA"), ("B365CH", "B365CD", "B365CA")):
        try:
            values = tuple(float(row[c]) for c in cols)
        except (KeyError, TypeError, ValueError):
            continue
        if all(v > 1.01 for v in values):
            return values
    return None


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


class Football:
    id = "football"
    name = "Football"
    description = "League football with a Dixon-Coles goal model, plus the Champions League, Europa League and Conference League rated by ClubElo when the clubs are not in the same fitted league."
    participant = "team"

    def __init__(self) -> None:
        self.matches: list[dict] = []
        self.models: dict = {}
        self.fixtures: list[Fixture] = []
        self.index = NameIndex(ALIASES)
        self.by_id: dict[str, Fixture] = {}
        self.fixture_ou: dict[tuple[str, str, str], tuple[float, float]] = {}
        self.fixture_meta: dict[tuple[str, str, str], dict] = {}
        self.fixture_best: dict[tuple[str, str, str], dict] = {}
        self.clubelo = ClubElo()
        self.europe_note: str | None = None
        self.available = True
        self.error: str | None = None
        self.data_through: str | None = None
        # True when league history is thin or absent and fixtures/predictions
        # are running on the fallback path (see _load). Never fatal on its own.
        self.degraded = False
        self.history_source: str = "none"

    def load(self) -> None:
        try:
            self._load()
        except Exception as exc:
            self.available = False
            self.error = str(exc)
            log.exception("football load failed")

    def _matches_from_football_data_co_uk(self) -> list[dict]:
        """Bulk history: one zip per season from football-data.co.uk.

        A season that fails to download is skipped, not fatal — the caller
        decides what to do with what came back. On Render this host is
        unreachable (``[Errno 101] Network is unreachable``), so a cold
        start with an empty cache gets nothing from here at all.
        """
        matches: list[dict] = []
        for season in SEASONS:
            url = f"https://www.football-data.co.uk/mmz4281/{season}/data.zip"
            path = cache_path("football", f"{season}.zip")
            try:
                # Fail fast: on Render this host is unreachable, and the old
                # 3x3 retries cost ~12s per season (~80s a cold start) before
                # the football-data.org fallback ever ran. One short attempt;
                # a miss here is skipped, never fatal.
                raw = cached_bytes(url, path, max_age_hours=settings.refresh_hours, timeout=10, attempts=1)
            except Exception as exc:
                log.warning("season %s unavailable: %s", season, exc)
                continue
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                for name in archive.namelist():
                    if not name.lower().endswith(".csv"):
                        continue
                    code = name.rsplit("/", 1)[-1].split(".")[0].upper()
                    text = _decode(archive.read(name))
                    for row in csv.DictReader(io.StringIO(text)):
                        played = _parse_date(row.get("Date", ""))
                        if played is None or row.get("FTHG", "") == "" or row.get("FTAG", "") == "":
                            continue
                        home, away = row.get("HomeTeam", "").strip(), row.get("AwayTeam", "").strip()
                        if not home or not away:
                            continue
                        try:
                            hg, ag = int(row["FTHG"]), int(row["FTAG"])
                        except ValueError:
                            continue
                        matches.append(
                            {
                                "date": played,
                                "competition": code,
                                "home": home,
                                "away": away,
                                "hg": hg,
                                "ag": ag,
                                "odds": _odds(row),
                                "ou": _ou_odds(row),
                                "hst": _num(row.get("HST")),
                                "ast": _num(row.get("AST")),
                                "hc": _num(row.get("HC")),
                                "ac": _num(row.get("AC")),
                                "hy": _num(row.get("HY")),
                                "ay": _num(row.get("AY")),
                                "hr": _num(row.get("HR")),
                                "ar": _num(row.get("AR")),
                                "close": _close_odds(row),
                                "season": season,
                                "referee": (row.get("Referee") or "").strip(),
                                "hthg": _num(row.get("HTHG")),
                                "htag": _num(row.get("HTAG")),
                                "time": (row.get("Time") or "").strip(),
                            }
                        )
        return matches

    def _matches_from_football_data_org(self) -> list[dict]:
        """Fallback history: finished matches via the football-data.org API.

        Only used when the .co.uk zips returned too little. Keyed by
        FOOTBALL_DATA_ORG_KEY (env var only); returns [] when the key is
        unset or the API fails, never raises.
        """
        try:
            from app.integrations import football_data_org

            return football_data_org.fetch_history_matches()
        except Exception as exc:  # noqa: BLE001
            log.warning("football-data.org history failed: %s", exc)
            return []

    def _load(self) -> None:
        # History first, from two independent sources. The old code raised
        # here when the .co.uk zips returned under 100 matches, which killed
        # the whole sport — including the ESPN fixtures, which come from a
        # different host that was working — and left the Football tab showing
        # "football-data.co.uk did not return enough results". History is
        # now a best-effort input; fixtures are what must not fail.
        matches = self._matches_from_football_data_co_uk()
        sources: list[str] = []
        if matches:
            sources.append("football-data.co.uk")
        if len(matches) < 100:
            fallback = self._matches_from_football_data_org()
            seen = {
                (m["date"], m["competition"], norm(m["home"]), norm(m["away"]))
                for m in matches
            }
            added = 0
            for row in fallback:
                key = (row["date"], row["competition"], norm(row["home"]), norm(row["away"]))
                if key in seen:
                    continue
                seen.add(key)
                matches.append(row)
                added += 1
            if added:
                sources.append(f"football-data.org (+{added})")
                log.info("football history topped up from football-data.org: +%s matches", added)
        self.history_source = ", ".join(sources) if sources else "none"
        # Persistent history cache (Postgres mirror when DATABASE_URL is
        # set): fitted history survives deploys instead of restarting from
        # the current season (~15 rounds) every cold start.
        if len(matches) < 100:
            try:
                from app import history_cache

                cached = history_cache.load()
                seen = {(m["date"], m["competition"], norm(m["home"]), norm(m["away"])) for m in matches}
                added = 0
                for row in cached:
                    key = (row["date"], row["competition"], norm(row["home"]), norm(row["away"]))
                    if key in seen:
                        continue
                    seen.add(key)
                    matches.append({"date": _parse_date(str(row["date"])) or date.today(),
                                    "competition": row["competition"], "home": row["home"],
                                    "away": row["away"], "hg": row["hg"], "ag": row["ag"],
                                    "odds": None, "ou": None, "season": None})
                    added += 1
                if added:
                    sources.append(f"history cache (+{added})")
                    self.history_source = ", ".join(sources)
            except Exception as exc:  # noqa: BLE001
                log.warning("history cache unavailable: %s", exc)
        self.degraded = len(matches) < 100
        if self.degraded:
            log.warning(
                "football history thin (%s matches from %s) — fixtures will load "
                "from ESPN and predictions fall back to ClubElo where no league is fitted",
                len(matches), self.history_source,
            )
        matches.sort(key=lambda item: item["date"])
        self.matches = matches
        try:
            from app import history_cache

            history_cache.save([{"date": m["date"].isoformat(), "competition": m["competition"],
                                 "home": m["home"], "away": m["away"], "hg": m["hg"], "ag": m["ag"]}
                                for m in matches])
        except Exception as exc:  # noqa: BLE001
            log.warning("history cache save failed: %s", exc)
        self.data_through = matches[-1]["date"].isoformat() if matches else None
        by_comp: dict[str, list] = defaultdict(list)
        for match in matches:
            by_comp[match["competition"]].append(match)
        self.models = {}
        for code, rows in by_comp.items():
            if len(rows) < 80:
                continue
            self.models[code] = self._cached_model(code, rows)
            seen_teams: set[str] = set()
            for row in rows:
                for team in (row["home"], row["away"]):
                    if team in seen_teams:
                        continue
                    seen_teams.add(team)
                    self.index.add(team, competition_id=code, competition_name=LEAGUES.get(code, code))
        self.clubelo.load()
        self._load_fixtures()
        if not self.fixtures:
            # Only this is fatal: no fixtures from any source, so there is
            # nothing for the tab to show. Say so plainly, naming the cause.
            raise RuntimeError(
                "Football fixtures unavailable — ESPN returned no fixtures and "
                f"no league history was loaded (history: {self.history_source})."
            )
        self.available = True
        self.error = None
        log.info(
            "football ready: %s matches (%s), %s leagues fitted, %s fixtures, through %s%s",
            len(matches), self.history_source, len(self.models), len(self.fixtures),
            self.data_through, " (degraded: ClubElo fallback)" if self.degraded else "",
        )

    def _cached_model(self, code: str, rows: list[dict]):
        fingerprint = f"{len(rows)}:{rows[-1]['date'].isoformat()}:{sum(r['hg'] + r['ag'] for r in rows)}"
        path = cache_path("models", f"football_{code}.json")
        if path.exists():
            try:
                raw = json.loads(path.read_text())
                if raw.get("fingerprint") == fingerprint:
                    from app.models.goals import GoalModel

                    return GoalModel.from_dict(raw["model"])
            except (OSError, ValueError, KeyError):
                pass
        fitted = fit_goals(
            [(r["date"], r["home"], r["away"], r["hg"], r["ag"]) for r in rows],
            half_life_days=settings.football_half_life_days,
            joint_mle=True,
        )
        path.write_text(json.dumps({"fingerprint": fingerprint, "model": fitted.to_dict()}))
        return fitted

    def _resolve_fixture_team(self, name: str, code: str) -> Candidate | None:
        """Resolve an ESPN fixture team, adding it to the index if needed.

        Fixtures must not depend on a fitted league model: when history is
        thin, a team may have no league rows at all, and the fixture still
        belongs on the tab (its prediction then comes from ClubElo).
        """
        try:
            return self.index.resolve(name, code)
        except PredictError:
            pass
        self.index.add(name, competition_id=code, competition_name=LEAGUES.get(code, code))
        try:
            return self.index.resolve(name, code)
        except PredictError:
            log.info("unmatched fixture team %s (%s)", name, code)
            return None

    def _load_fixtures(self) -> None:
        odds_by_key = self._fixture_odds()
        today = date.today()
        horizon = today + timedelta(days=16)
        fixtures: list[Fixture] = []
        seen: set[tuple] = set()
        for slug, code in ESPN_LEAGUES:
            current = scoreboard("soccer", slug, max_age_hours=6)
            days = calendar_days(current, today, horizon)
            payloads = [current] if current else []
            for day in days:
                extra = scoreboard("soccer", slug, day, max_age_hours=6)
                if extra:
                    payloads.append(extra)
            for payload in payloads:
                for event, comp in iter_competitions(payload):
                    state = event_state(comp, event)
                    if state == "post":
                        self._maybe_add_result(code, event, comp)
                        continue
                    if state not in {"pre", "in"}:
                        continue
                    home = away = None
                    for side in comp.get("competitors") or []:
                        if side.get("homeAway") == "home":
                            home = side_name(side)
                        elif side.get("homeAway") == "away":
                            away = side_name(side)
                    if not home or not away:
                        continue
                    start = comp.get("date") or event.get("date")
                    day = (start or "")[:10]
                    home_row = self._resolve_fixture_team(home, code)
                    away_row = self._resolve_fixture_team(away, code)
                    if home_row is None or away_row is None:
                        continue
                    ident = (code, day, home_row.name, away_row.name)
                    if ident in seen:
                        continue
                    seen.add(ident)
                    odds = odds_by_key.get((day, home_row.key, away_row.key))
                    fixture_id = f"fb_{code}_{day}_{home_row.key}_{away_row.key}".replace(" ", "-")
                    fixture = Fixture(
                        id=fixture_id,
                        sport=self.id,
                        competition_id=code,
                        competition_name=LEAGUES.get(code, code),
                        start_time=start,
                        home=home_row.name,
                        away=away_row.name,
                        status="live" if state == "in" else "scheduled",
                        odds=odds,
                        home_key=home_row.key,
                        away_key=away_row.key,
                        extra={"ou": self.fixture_ou.get((day, home_row.key, away_row.key)),
                               "best": self.fixture_best.get((day, home_row.key, away_row.key)) or {},
                               "meta": self.fixture_meta.get((day, home_row.key, away_row.key)) or {}},
                    )
                    fixtures.append(fixture)
        self._load_europe(fixtures, seen)
        fixtures.sort(key=lambda item: item.start_time or "")
        self.fixtures = fixtures
        self.by_id = {item.id: item for item in fixtures}

    def _load_europe(self, fixtures: list[Fixture], seen: set[tuple]) -> None:
        today = date.today()
        horizon = today + timedelta(days=16)
        notes: list[str] = []
        for slug, code, name, badge in EUROPE:
            try:
                current = scoreboard("soccer", slug, max_age_hours=6)
            except Exception as exc:
                notes.append(f"{name}: {exc}")
                log.warning("%s scoreboard failed: %s", code, exc)
                continue
            if not current:
                notes.append(f"{name}: scoreboard unavailable")
                log.info("%s fixtures: 0 (scoreboard unavailable)", code)
                continue
            days = calendar_days(current, today, horizon)
            payloads = [current]
            for day in days:
                extra = scoreboard("soccer", slug, day, max_age_hours=6)
                if extra:
                    payloads.append(extra)
            added = 0
            for payload in payloads:
                for event, comp in iter_competitions(payload):
                    state = event_state(comp, event)
                    if state not in {"pre", "in"}:
                        continue
                    home = away = None
                    for side in comp.get("competitors") or []:
                        if side.get("homeAway") == "home":
                            home = side_name(side)
                        elif side.get("homeAway") == "away":
                            away = side_name(side)
                    if not home or not away:
                        continue
                    start = comp.get("date") or event.get("date")
                    day = (start or "")[:10]
                    ident = (code, day, norm(home), norm(away))
                    if ident in seen:
                        continue
                    seen.add(ident)
                    home_club = self.clubelo.match(home)
                    away_club = self.clubelo.match(away)
                    fixture = Fixture(
                        id=f"fb_{code}_{day}_{norm(home)}_{norm(away)}".replace(" ", "-"),
                        sport=self.id,
                        competition_id=code,
                        competition_name=name,
                        start_time=start,
                        home=home,
                        away=away,
                        status="live" if state == "in" else "scheduled",
                        badge=badge,
                        extra={
                            "home_elo": None if home_club is None else home_club.elo,
                            "away_elo": None if away_club is None else away_club.elo,
                            "home_club": None if home_club is None else home_club.name,
                            "away_club": None if away_club is None else away_club.name,
                        },
                    )
                    fixtures.append(fixture)
                    added += 1
            log.info("%s fixtures: %s", code, added)
        self.europe_note = "; ".join(notes) if notes else None

    def _maybe_add_result(self, code: str, event: dict, comp: dict) -> None:
        home = away = None
        hs = as_ = None
        for side in comp.get("competitors") or []:
            if side.get("homeAway") == "home":
                home, hs = side_name(side), side_score(side)
            elif side.get("homeAway") == "away":
                away, as_ = side_name(side), side_score(side)
        start = (comp.get("date") or event.get("date") or "")[:10]
        if not home or not away or hs is None or as_ is None or not start:
            return
        try:
            played = date.fromisoformat(start)
            home_row = self.index.resolve(home, code)
            away_row = self.index.resolve(away, code)
        except (PredictError, ValueError):
            return
        if any(m["date"] == played and m["home"] == home_row.name and m["away"] == away_row.name for m in self.matches):
            return
        if played < date.today() - timedelta(days=5):
            return
        self.matches.append(
            {
                "date": played,
                "competition": code,
                "home": home_row.name,
                "away": away_row.name,
                "hg": int(hs),
                "ag": int(as_),
                "odds": None,
            }
        )

    def _fixture_odds(self) -> dict[tuple[str, str, str], tuple[float, float, float]]:
        path = cache_path("football", "fixtures.csv")
        url = "https://www.football-data.co.uk/fixtures.csv"
        found: dict[tuple[str, str, str], tuple[float, float, float]] = {}
        try:
            # Fail fast, as with the season zips above: one short attempt.
            raw = cached_bytes(url, path, max_age_hours=6, timeout=10, attempts=1)
        except Exception as exc:
            log.info("fixtures.csv unavailable: %s", exc)
            return found
        for row in csv.DictReader(io.StringIO(_decode(raw))):
            played = _parse_date(row.get("Date", ""))
            prices = _odds(row)
            if played is None or prices is None:
                continue
            home, away = row.get("HomeTeam", ""), row.get("AwayTeam", "")
            key = (played.isoformat(), self.index.key_of(home), self.index.key_of(away))
            found[key] = prices
            ou = _ou_odds(row)
            if ou:
                self.fixture_ou[key] = ou
            best = {}
            for label, col in (("home", "MaxH"), ("draw", "MaxD"), ("away", "MaxA"), ("over25", "Max>2.5"), ("under25", "Max<2.5"),
                               ("home_avg", "AvgH"), ("draw_avg", "AvgD"), ("away_avg", "AvgA"), ("over25_avg", "Avg>2.5"), ("under25_avg", "Avg<2.5")):
                value = _num(row.get(col))
                if value and value > 1.01:
                    best[label] = value
            if best:
                self.fixture_best[key] = best
            self.fixture_meta[key] = {"referee": (row.get("Referee") or "").strip(), "time": (row.get("Time") or "").strip(),
                                      "league": (row.get("Div") or "").strip()}
        return found

    def describe(self) -> dict:
        model = (
            "Dixon-Coles for a shared league; ClubElo plus a Dixon-Coles scoreline grid for European ties"
            if self.models
            else "ClubElo plus a Dixon-Coles scoreline grid — league history is unavailable, "
                 "so no domestic league is fitted right now"
        )
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "participant": self.participant,
            # Available means the tab has fixtures. A sport with no fitted
            # league is degraded, not dead: its fixtures still load from
            # ESPN and its predictions come from ClubElo.
            "available": self.available,
            "error": self.error,
            "model": model,
            "data_through": self.data_through,
            "competitions": self.competitions(),
        }

    def competitions(self) -> list[dict]:
        counts: dict[str, int] = defaultdict(int)
        for match in self.matches:
            counts[match["competition"]] += 1
        rows = []
        for code in self.models:
            rows.append(
                {
                    "id": code,
                    "name": LEAGUES.get(code, code),
                    "matches": counts[code],
                }
            )
        rows.sort(key=lambda item: (-LEAGUE_QUALITY.get(item["id"], -1), item["name"]))
        europe = []
        for _slug, code, name, badge in EUROPE:
            europe.append(
                {
                    "id": code,
                    "name": name,
                    "matches": sum(1 for fixture in self.fixtures if fixture.competition_id == code),
                    "badge": badge,
                }
            )
        return europe + rows

    def fixtures_public(self, competition: str | None, days: int) -> list[dict]:
        today = date.today()
        until = today + timedelta(days=max(1, min(days, 30)))
        rows = []
        for fixture in self.fixtures:
            if competition and fixture.competition_id != competition:
                continue
            stamp = (fixture.start_time or "")[:10]
            try:
                when = date.fromisoformat(stamp) if stamp else today
            except ValueError:
                when = today
            if when > until:
                continue
            rows.append(fixture.public())
        return rows

    def suggest(self, query: str, competition: str | None, limit: int) -> list[dict]:
        return self.index.suggest(query, competition, limit)

    def predict(
        self,
        *,
        home: str | None = None,
        away: str | None = None,
        competition: str | None = None,
        fixture_id: str | None = None,
        **_ignored,
    ) -> dict:
        if not self.available:
            raise PredictError(self.error or "Football data is not loaded.", status=503)
        odds = None
        start = None
        time_label = None
        fixture_competition_name: str | None = None
        if fixture_id:
            fixture = self.by_id.get(fixture_id)
            if fixture is None:
                raise PredictError("Fixture not found.", status=404)
            if fixture.competition_id in EUROPE_BY_ID:
                return self._european_fixture(fixture)
            home_row = self.index.resolve(fixture.home, fixture.competition_id)
            away_row = self.index.resolve(fixture.away, fixture.competition_id)
            competition = fixture.competition_id
            fixture_competition_name = fixture.competition_name
            odds = fixture.odds
            start = fixture.start_time
            fixture_id = fixture.id
        else:
            home_row = self.index.resolve(home or "", competition)
            away_row = self.index.resolve(away or "", competition)
            if home_row.name == away_row.name and home_row.competition_id == away_row.competition_id:
                raise PredictError("Pick two different teams.")
            fixture = self._upcoming(home_row, away_row)
            if fixture is not None:
                odds = fixture.odds
                start = fixture.start_time
                fixture_id = fixture.id
                competition = competition or fixture.competition_id
                fixture_competition_name = fixture.competition_name
        if home_row.competition_id == away_row.competition_id and home_row.competition_id in self.models:
            return self._same_league(home_row, away_row, odds, start, fixture_id)
        pair = self._elo_pair(home_row.name, away_row.name)
        if pair is not None:
            # Degraded path: the league has no fitted model (its history
            # source was down), so the prediction is ClubElo, labelled as
            # such by _from_elo — never a silent Dixon-Coles number.
            return self._from_elo(
                home_row.name,
                away_row.name,
                pair[0],
                pair[1],
                start,
                fixture_id,
                competition_id=competition if fixture_competition_name else None,
                competition_name=fixture_competition_name
                or f"{home_row.competition_name} vs {away_row.competition_name}",
            )
        if home_row.competition_id in self.models and away_row.competition_id in self.models:
            return self._cross_league(home_row, away_row, start, fixture_id)
        raise PredictError(
            f"No fitted league model and no ClubElo rating for {home_row.name} vs {away_row.name} — "
            "league history is unavailable right now, so this fixture cannot be priced.",
            status=422,
        )

    def _try_resolve(self, name: str):
        try:
            return self.index.resolve(name)
        except PredictError:
            return None

    def _elo_pair(self, home: str, away: str) -> tuple[float, float] | None:
        if not self.clubelo.available:
            return None
        home_club = self.clubelo.match(home)
        away_club = self.clubelo.match(away)
        if home_club is None or away_club is None or home_club.slug == away_club.slug:
            return None
        return home_club.elo, away_club.elo

    def _european_fixture(self, fixture: Fixture) -> dict:
        _slug, name, _badge = EUROPE_BY_ID[fixture.competition_id]
        home_row = self._try_resolve(fixture.home)
        away_row = self._try_resolve(fixture.away)
        if (
            home_row
            and away_row
            and home_row.competition_id == away_row.competition_id
            and home_row.competition_id in self.models
            and home_row.name != away_row.name
        ):
            payload = self._same_league(home_row, away_row, fixture.odds, fixture.start_time, fixture.id)
            payload["competition_id"] = fixture.competition_id
            payload["competition_name"] = name
            payload["analysis"]["key_factors"].append(
                "Both clubs are in the same league this model has fitted, so the scoreline is that Dixon-Coles fit rather than ClubElo."
            )
            return payload
        pair = self._elo_pair(fixture.home, fixture.away)
        if pair is not None:
            return self._from_elo(
                fixture.home,
                fixture.away,
                pair[0],
                pair[1],
                fixture.start_time,
                fixture.id,
                competition_id=fixture.competition_id,
                competition_name=name,
            )
        if home_row and away_row and home_row.name != away_row.name:
            payload = self._cross_league(home_row, away_row, fixture.start_time, fixture.id)
            payload["competition_id"] = fixture.competition_id
            payload["competition_name"] = name
            payload["warnings"].append("ClubElo had no rating for at least one club, so this is the domestic cross-league prior.")
            return payload
        detail = self.clubelo.error or "ClubElo ratings are not loaded."
        raise PredictError(
            f"No fitted league and no ClubElo rating for {fixture.home} vs {fixture.away}. {detail}",
            status=422,
        )

    def _from_elo(
        self,
        home: str,
        away: str,
        elo_home: float,
        elo_away: float,
        start,
        fixture_id,
        *,
        competition_id: str | None,
        competition_name: str,
    ) -> dict:
        lam_h, lam_a = elo_to_lambdas(elo_home, elo_away)
        matrix = goal_matrix(lam_h, lam_a, -0.1)
        home_p, draw_p, away_p = outcome_probs(matrix)
        gh, ga = expected_goals(matrix)
        top = top_scorelines(matrix, 6)
        over, under = over_under(matrix, 2.5)
        over3, under3 = over_under(matrix, 3.5)
        yes, no = both_teams_score(matrix)
        leader_label, leader_key, leader_p = self._leader_label(home, away, home_p, draw_p, away_p)
        home_row = self._try_resolve(home)
        away_row = self._try_resolve(away)
        form = []
        if home_row:
            form.append(f"{home_row.name}: {self._form(home_row.competition_id, home_row.name)}")
        if away_row:
            form.append(f"{away_row.name}: {self._form(away_row.competition_id, away_row.name)}")
        summary = (
            f"{likely_line(leader_label, leader_key, leader_p)} "
            f"The single most likely score is {top[0][0]}–{top[0][1]} ({pct(top[0][2])}), "
            f"with expected goals {gh:.2f}–{ga:.2f}. "
            "The rates come from the ClubElo gap, not from a Dixon-Coles fit of this competition."
        )
        return prediction_payload(
            sport=self.id,
            sport_name=self.name,
            competition_id=competition_id,
            competition_name=competition_name,
            fixture_id=fixture_id,
            start_time=start,
            home=home,
            away=away,
            model="ClubElo difference to expected goals, then a Dixon-Coles scoreline grid",
            confidence=confidence_payload(
                0.42,
                "Low confidence. ClubElo puts the clubs on one scale, but the conversion from that gap into goals is a fixed prior, not a fit of this competition.",
            ),
            outcomes=[
                {"key": "home", "label": home, "probability": home_p},
                {"key": "draw", "label": "Draw", "probability": draw_p},
                {"key": "away", "label": away, "probability": away_p},
            ],
            expected={"label": "Expected goals", "home": round(gh, 2), "away": round(ga, 2)},
            most_likely_scores=[{"label": f"{h}–{a}", "probability": p} for h, a, p in top],
            markets=[
                {"key": "ou25", "label": "Over/under 2.5 goals", "selections": [
                    {"label": "Over 2.5", "probability": over}, {"label": "Under 2.5", "probability": under}
                ]},
                {"key": "ou35", "label": "Over/under 3.5 goals", "selections": [
                    {"label": "Over 3.5", "probability": over3}, {"label": "Under 3.5", "probability": under3}
                ]},
                {"key": "btts", "label": "Both teams to score", "selections": [
                    {"label": "Yes", "probability": yes}, {"label": "No", "probability": no}
                ]},
            ],
            score_matrix=matrix_payload(matrix),
            ratings={
                "home": {"name": home, "elo": round(elo_home, 1)},
                "away": {"name": away, "elo": round(elo_away, 1)},
            },
            analysis={
                "summary": summary,
                "form": " ".join(form) or "Neither club is in a domestic league this server has fitted, so there is no league form line.",
                "head_to_head": "Head-to-head is not taken from ClubElo. The rating already includes earlier meetings only as part of each club's number.",
                "key_factors": [
                    f"ClubElo: {home} {elo_home:.0f}, {away} {elo_away:.0f}. The home club is given 100 points on top, which is ClubElo's own home edge.",
                    "Equal clubs are treated as 1.45 and 1.15 expected goals. That split fixes the conversion and was not tuned on Champions League results.",
                    "Those rates go through the same Dixon-Coles low-score correction used for league matches, with rho fixed at -0.1.",
                    "There is no bookmaker blend on these matches.",
                ],
                "confidence_note": "A large rating gap is not the same as a confident scoreline. Football scores stay noisy, and this conversion is a prior.",
            },
            market_used=False,
            data_through=self.data_through,
            warnings=["European and other cross-league scorelines use ClubElo, not a competition-specific Dixon-Coles fit."],
        )

    def _upcoming(self, home_row, away_row) -> Fixture | None:
        for fixture in self.fixtures:
            if fixture.home == home_row.name and fixture.away == away_row.name:
                return fixture
            if fixture.home == away_row.name and fixture.away == home_row.name:
                return None
        return None

    def _history(self, competition: str, team: str) -> list[dict]:
        return [m for m in self.matches if m["competition"] == competition and (m["home"] == team or m["away"] == team)]

    def _form(self, competition: str, team: str) -> str:
        rows = self._history(competition, team)[-5:]
        if not rows:
            return f"No recent {LEAGUES.get(competition, competition)} matches."
        letters = []
        bits = []
        for match in rows:
            home = match["home"] == team
            scored, conceded = (match["hg"], match["ag"]) if home else (match["ag"], match["hg"])
            letters.append("W" if scored > conceded else "L" if scored < conceded else "D")
            bits.append(f"{'H' if home else 'A'} {scored}-{conceded} vs {match['away'] if home else match['home']}")
        return f"{' '.join(letters)} (most recent last). {'; '.join(bits)}."

    def _h2h(self, competition: str, home: str, away: str) -> str:
        rows = [
            m
            for m in self.matches
            if m["competition"] == competition and {m["home"], m["away"]} == {home, away}
        ][-6:]
        if not rows:
            return "No head-to-head in this league sample."
        hw = aw = dr = 0
        for match in rows:
            if match["hg"] == match["ag"]:
                dr += 1
            elif (match["home"] == home and match["hg"] > match["ag"]) or (match["away"] == home and match["ag"] > match["hg"]):
                hw += 1
            else:
                aw += 1
        last = rows[-1]
        return (
            f"Last {len(rows)} meetings: {home} {hw}, {away} {aw}, draws {dr}. "
            f"Latest: {last['home']} {last['hg']}-{last['ag']} {last['away']} on {last['date'].isoformat()}."
        )

    def _same_league(self, home_row, away_row, odds, start, fixture_id) -> dict:
        code = home_row.competition_id
        if odds is None and settings.odds_api_key and code == "E0":
            from app.data.optional_odds import optional_match_odds

            odds = optional_match_odds("soccer_epl", home_row.name, away_row.name)
        model = self.models[code]
        lam_h, lam_a = model.lambdas(home_row.name, away_row.name)
        matrix = goal_matrix(lam_h, lam_a, model.rho)
        market_used = False
        pure = outcome_probs(matrix)
        if odds:
            market = tuple(devig(list(odds)))
            matrix = blend_market(matrix, market, settings.market_weight)
            market_used = True
        else:
            market = None
        home_p, draw_p, away_p = outcome_probs(matrix)
        gh, ga = expected_goals(matrix)
        known = model.known(home_row.name) and model.known(away_row.name)
        samples = (
            len(self._history(code, home_row.name)),
            len(self._history(code, away_row.name)),
        )
        score = 0.5
        if min(samples) >= 20:
            score += 0.12
        if min(samples) >= 38:
            score += 0.08
        if min(samples) < 8 or not known:
            score -= 0.16
        if market and market_used:
            gap = 0.5 * sum(abs(a - b) for a, b in zip(pure, market))
            score += 0.08 if gap < 0.06 else -0.1 if gap > 0.16 else 0.0
        else:
            score -= 0.04
        score = max(0.22, min(0.84, score))
        level = "high" if score >= 0.68 else "medium" if score >= 0.45 else "low"
        top = top_scorelines(matrix, 6)
        over, under = over_under(matrix, 2.5)
        over3, under3 = over_under(matrix, 3.5)
        yes, no = both_teams_score(matrix)
        factors = [
            f"{home_row.name} {self._rate_phrase(model, home_row.name)} at home in the {LEAGUES.get(code, code)}.",
            f"{away_row.name} {self._rate_phrase(model, away_row.name)}.",
            "Home advantage in this fit is about "
            f"{(math.exp(model.home_adv) - 1) * 100:.0f}% more home goals than away goals, all else equal.",
        ]
        if market_used:
            factors.append("Pre-match average prices from football-data.co.uk were blended in at half weight, after removing the overround.")
        else:
            factors.append("No current bookmaker price was available, so this is the goal model on its own.")
        if min(samples) < 12:
            factors.append("One side has a short sample in this league, so the ratings lean on the league average.")
        leader_label, leader_key, leader_p = self._leader_label(home_row.name, away_row.name, home_p, draw_p, away_p)
        summary = (
            f"{likely_line(leader_label, leader_key, leader_p)} "
            f"The single most likely score is {top[0][0]}–{top[0][1]} ({pct(top[0][2])}), "
            f"with expected goals {gh:.2f}–{ga:.2f}. Nearby scores carry plenty of the remaining probability."
        )
        return prediction_payload(
            sport=self.id,
            sport_name=self.name,
            competition_id=code,
            competition_name=LEAGUES.get(code, code),
            fixture_id=fixture_id,
            start_time=start,
            home=home_row.name,
            away=away_row.name,
            model=f"{model.method} + market blend" if market_used else model.method,
            confidence=confidence_payload(
                score,
                f"{level.capitalize()} confidence in the probability estimate. "
                "That is not the same thing as a lopsided match: a near coin-flip can still be estimated confidently.",
            ),
            outcomes=[
                {"key": "home", "label": home_row.name, "probability": home_p},
                {"key": "draw", "label": "Draw", "probability": draw_p},
                {"key": "away", "label": away_row.name, "probability": away_p},
            ],
            expected={"label": "Expected goals", "home": round(gh, 2), "away": round(ga, 2)},
            most_likely_scores=[{"label": f"{h}–{a}", "probability": p} for h, a, p in top],
            markets=[
                {"key": "ou25", "label": "Over/under 2.5 goals", "selections": [
                    {"label": "Over 2.5", "probability": over}, {"label": "Under 2.5", "probability": under}
                ]},
                {"key": "ou35", "label": "Over/under 3.5 goals", "selections": [
                    {"label": "Over 3.5", "probability": over3}, {"label": "Under 3.5", "probability": under3}
                ]},
                {"key": "btts", "label": "Both teams to score", "selections": [
                    {"label": "Yes", "probability": yes}, {"label": "No", "probability": no}
                ]},
            ],
            score_matrix=matrix_payload(matrix),
            ratings={
                "home": {"name": home_row.name, "attack": round(model.attack.get(home_row.name, 0.0), 3), "defense": round(model.defense.get(home_row.name, 0.0), 3)},
                "away": {"name": away_row.name, "attack": round(model.attack.get(away_row.name, 0.0), 3), "defense": round(model.defense.get(away_row.name, 0.0), 3)},
            },
            analysis={
                "summary": summary,
                "form": f"{home_row.name}: {self._form(code, home_row.name)} {away_row.name}: {self._form(code, away_row.name)}",
                "head_to_head": self._h2h(code, home_row.name, away_row.name),
                "key_factors": factors,
                "confidence_note": "Confidence reflects how much relevant history and, where used, how closely the book agrees. It is capped because football scores are noisy.",
            },
            market_used=market_used,
            data_through=self.data_through,
        )

    def _cross_league(self, home_row, away_row, start, fixture_id) -> dict:
        home_model = self.models.get(home_row.competition_id)
        away_model = self.models.get(away_row.competition_id)
        if home_model is None or away_model is None:
            raise PredictError("Those teams are not in a league this server has fitted.", status=404)
        qh = LEAGUE_QUALITY.get(home_row.competition_id, 0.0)
        qa = LEAGUE_QUALITY.get(away_row.competition_id, 0.0)
        ah = home_model.attack.get(home_row.name, 0.0) + qh
        dh = home_model.defense.get(home_row.name, 0.0) - qh
        aa = away_model.attack.get(away_row.name, 0.0) + qa
        da = away_model.defense.get(away_row.name, 0.0) - qa
        lam_h = math.exp(min(2.2, max(-2.2, 0.12 + 0.24 + ah + da)))
        lam_a = math.exp(min(2.2, max(-2.2, 0.12 + aa + dh)))
        matrix = goal_matrix(lam_h, lam_a, -0.08)
        home_p, draw_p, away_p = outcome_probs(matrix)
        gh, ga = expected_goals(matrix)
        top = top_scorelines(matrix, 5)
        over, under = over_under(matrix, 2.5)
        yes, no = both_teams_score(matrix)
        summary = (
            f"{likely_line(*self._leader_label(home_row.name, away_row.name, home_p, draw_p, away_p))} "
            "These clubs are not in the same fitted league, so the scoreline is a rough cross-league adjustment, not a Dixon-Coles match price."
        )
        return prediction_payload(
            sport=self.id,
            sport_name=self.name,
            competition_id=None,
            competition_name=f"{home_row.competition_name} vs {away_row.competition_name}",
            fixture_id=fixture_id,
            start_time=start,
            home=home_row.name,
            away=away_row.name,
            model="cross-league goal adjustment",
            confidence=confidence_payload(0.34, "Low confidence. League ratings are not on one shared scale, and this prior only sketches the gap."),
            outcomes=[
                {"key": "home", "label": home_row.name, "probability": home_p},
                {"key": "draw", "label": "Draw", "probability": draw_p},
                {"key": "away", "label": away_row.name, "probability": away_p},
            ],
            expected={"label": "Expected goals", "home": round(gh, 2), "away": round(ga, 2)},
            most_likely_scores=[{"label": f"{h}–{a}", "probability": p} for h, a, p in top],
            markets=[
                {"key": "ou25", "label": "Over/under 2.5 goals", "selections": [
                    {"label": "Over 2.5", "probability": over}, {"label": "Under 2.5", "probability": under}
                ]},
                {"key": "btts", "label": "Both teams to score", "selections": [
                    {"label": "Yes", "probability": yes}, {"label": "No", "probability": no}
                ]},
            ],
            score_matrix=matrix_payload(matrix),
            analysis={
                "summary": summary,
                "form": f"{home_row.name}: {self._form(home_row.competition_id, home_row.name)} {away_row.name}: {self._form(away_row.competition_id, away_row.name)}",
                "head_to_head": "Head-to-head across leagues is not in this sample.",
                "key_factors": [
                    "Each club is rated inside its own league, then shifted by a fixed league-quality prior.",
                    "There is no market blend on cross-league matchups.",
                    "Use this as a conversation, not a price.",
                ],
                "confidence_note": "Cross-league requests are capped at low confidence on purpose.",
            },
            market_used=False,
            data_through=self.data_through,
            warnings=["Different competitions: this is much less reliable than a same-league prediction."],
        )

    @staticmethod
    def _leader_label(home, away, home_p, draw_p, away_p):
        if home_p >= draw_p and home_p >= away_p:
            return home, "home", home_p
        if away_p >= draw_p:
            return away, "away", away_p
        return "Draw", "draw", draw_p

    @staticmethod
    def _rate_phrase(model, team: str) -> str:
        attack = model.attack.get(team, 0.0)
        defense = model.defense.get(team, 0.0)
        if not model.known(team):
            return "has too little league history here and is treated as average"
        def band(value: float, high: str, good: str, low: str, soft: str) -> str:
            if value > 0.22:
                return high
            if value > 0.07:
                return good
            if value < -0.22:
                return low
            if value < -0.07:
                return soft
            return "about-average"
        attack_txt = band(attack, "strong", "above-average", "weak", "slightly soft")
        # Higher defence parameter means more goals conceded.
        defence_txt = band(-defense, "excellent", "solid", "leaky", "slightly soft")
        return f"have {attack_txt} attacking numbers and {defence_txt} defensive numbers relative to this league"
