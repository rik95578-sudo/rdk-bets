"""ClubElo ratings for clubs that do not share a domestic Dixon-Coles league.

The documented feed is the CSV at http://api.clubelo.com/YYYY-MM-DD, plus one
club's history at http://api.clubelo.com/<Club>. That host often accepts the
connection and then sends nothing. When it does, the public ranking page on
https://clubelo.com/Ranking is the same table (slug, name, Elo), and a club
page carries the match-by-match history. Neither needs an API key.
"""

from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

import httpx

from app.naming import norm, score_keys
from app.store import cache_path, read_fresh

log = logging.getLogger("rdk.clubelo")

# Letters that NFKD does not turn into ASCII, so "København" would become "k benhavn".
_SCAND = str.maketrans({"ø": "o", "Ø": "o", "æ": "a", "Æ": "a", "å": "a", "Å": "a"})


def _fold(text: str) -> str:
    return norm((text or "").translate(_SCAND))

API = "http://api.clubelo.com"
RANKING_URL = "https://clubelo.com/Ranking"
_ROW_RE = re.compile(
    r'href="/([^"]+)">([^<]+)<span[^>]*></span></a></td>\', \'([0-9.]+)\'',
)
_VEGA_RE = re.compile(r"var vegaJson = (\{.*?\});\s*", re.S)

# ESPN and football-data names that ClubElo spells differently, or that a
# fuzzy match would send to the wrong club (Inter Miami, Sporting Cristal, AZ Picerno).
ALIASES = {
    "manchester city": "Man City",
    "manchester united": "Man United",
    "man utd": "Man United",
    "nottingham forest": "Forest",
    "tottenham hotspur": "Tottenham",
    "wolverhampton wanderers": "Wolves",
    "wolverhampton": "Wolves",
    "west ham united": "West Ham",
    "brighton and hove albion": "Brighton",
    "newcastle united": "Newcastle",
    "leicester city": "Leicester",
    "leeds united": "Leeds",
    "afc bournemouth": "Bournemouth",
    "bayern munich": "Bayern München",
    "bayern munchen": "Bayern München",
    "borussia dortmund": "Dortmund",
    "bayer leverkusen": "Leverkusen",
    "rb leipzig": "RB Leipzig",
    "rasenballsport leipzig": "RB Leipzig",
    "atletico madrid": "Atlético",
    "atletico de madrid": "Atlético",
    "athletic bilbao": "Athletic Club",
    "athletic club": "Athletic Club",
    "real sociedad": "Real Sociedad",
    "inter milan": "Internazionale",
    "internazionale": "Internazionale",
    "fc internazionale": "Internazionale",
    "ac milan": "Milan",
    "paris saint germain": "Paris SG",
    "paris saint-germain": "Paris SG",
    "psg": "Paris SG",
    "olympique de marseille": "Marseille",
    "olympique marseille": "Marseille",
    "olympique lyonnais": "Lyon",
    "as monaco": "Monaco",
    "as roma": "Roma",
    "sporting cp": "Sporting",
    "sporting lisbon": "Sporting",
    "sl benfica": "Benfica",
    "fc porto": "Porto",
    "ajax amsterdam": "Ajax",
    "psv eindhoven": "PSV",
    "feyenoord rotterdam": "Feyenoord",
    "viking fk": "Viking",
    "aek athens": "AEK",
    "az alkmaar": "AZ",
    "sk sturm graz": "Sturm Graz",
    "club brugge": "Brugge",
    "vfb stuttgart": "Stuttgart",
    "shakhtar donetsk": "Shakhtar",
    "sparta prague": "Sparta Praha",
    "slovan bratislava": "Slovan",
    "tsg hoffenheim": "Hoffenheim",
    "red star belgrade": "Crvena Zvezda",
    "crvena zvezda": "Crvena Zvezda",
    "fc copenhagen": "FC Kobenhavn",
    "fc kobenhavn": "FC Kobenhavn",
    "f c kobenhavn": "FC Kobenhavn",
    "ssc napoli": "Napoli",
    "atalanta bc": "Atalanta",
    "stade rennais": "Rennes",
}
_NORM_ALIASES = {_fold(key): value for key, value in ALIASES.items()}


@dataclass(frozen=True)
class EloClub:
    slug: str
    name: str
    elo: float


def elo_to_lambdas(elo_home: float, elo_away: float) -> tuple[float, float]:
    """Expected goals from a ClubElo gap. Not fitted on Champions League results.

    ClubElo's own match forecast adds 100 points to the home club. Equal clubs
    are given 1.45 and 1.15 expected goals, a typical European home split. Those
    two rates fix the intercept and the slope. A Dixon-Coles grid is applied
    afterwards by the caller.
    """
    import math

    home_adv = 100.0
    log_home = math.log(1.45)
    log_away = math.log(1.15)
    center = 0.5 * (log_home + log_away)
    slope = (log_home - log_away) / (2.0 * home_adv)
    gap = elo_home - elo_away
    lam_h = math.exp(_clip_log(center + slope * (gap + home_adv)))
    lam_a = math.exp(_clip_log(center - slope * (gap + home_adv)))
    return lam_h, lam_a


def _clip_log(value: float) -> float:
    return max(-1.2, min(1.3, value))


def parse_ranking_html(raw: bytes) -> list[EloClub]:
    text = raw.decode("utf-8", errors="replace")
    clubs: list[EloClub] = []
    seen: set[str] = set()
    for slug, name, elo in _ROW_RE.findall(text):
        if slug in seen or not name.strip():
            continue
        seen.add(slug)
        clubs.append(EloClub(slug=slug, name=name.strip(), elo=float(elo)))
    if len(clubs) < 50:
        raise ValueError(f"ClubElo ranking page did not contain a ratings table ({len(clubs)} rows)")
    return clubs


def parse_ratings_csv(raw: bytes) -> list[EloClub]:
    text = raw.decode("utf-8-sig", errors="replace")
    clubs: list[EloClub] = []
    for row in csv.DictReader(io.StringIO(text)):
        name = (row.get("Club") or "").strip()
        elo = row.get("Elo")
        if not name or elo in (None, ""):
            continue
        slug = re.sub(r"[^A-Za-z0-9]", "", name)
        clubs.append(EloClub(slug=slug or name, name=name, elo=float(elo)))
    if len(clubs) < 50:
        raise ValueError(f"ClubElo CSV did not contain a ratings table ({len(clubs)} rows)")
    return clubs


def parse_history_html(raw: bytes) -> list[tuple[date, float]]:
    text = raw.decode("utf-8", errors="replace")
    match = _VEGA_RE.search(text)
    if not match:
        return []
    import json

    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError:
        return []
    points: list[tuple[date, float]] = []
    for rows in (payload.get("datasets") or {}).values():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or "Date" not in row or "Elo" not in row:
                continue
            stamp = str(row["Date"])[:10]
            try:
                points.append((date.fromisoformat(stamp), float(row["Elo"])))
            except (TypeError, ValueError):
                continue
    points.sort(key=lambda item: item[0])
    return points


def elo_on(history: list[tuple[date, float]], played: date) -> float | None:
    """Rating in force before the match, so the result has not moved it yet."""
    chosen: float | None = None
    for when, elo in history:
        if when < played:
            chosen = elo
        else:
            break
    return chosen


def _reserve(name: str) -> bool:
    folded = norm(name)
    return folded.endswith(" b") or folded.endswith(" ii") or " u23" in folded or folded.startswith("jong ")


class ClubElo:
    api_down = False

    def __init__(self) -> None:
        self.clubs: list[EloClub] = []
        self.by_norm: dict[str, EloClub] = {}
        self.available = False
        self.error: str | None = None

    def load(self) -> None:
        try:
            self.clubs = _load_table()
            self.by_norm = {}
            for club in self.clubs:
                self.by_norm.setdefault(norm(club.name), club)
            self.available = True
            self.error = None
            log.info("clubelo ratings: %s clubs", len(self.clubs))
        except Exception as exc:
            self.clubs = []
            self.by_norm = {}
            self.available = False
            self.error = str(exc)
            log.warning("clubelo unavailable: %s", exc)

    def match(self, name: str) -> EloClub | None:
        if not self.available or not name:
            return None
        folded = _fold(name)
        alias = _NORM_ALIASES.get(folded) or ALIASES.get(name.strip().lower())
        if alias:
            hit = self.by_norm.get(norm(alias))
            if hit:
                return hit
        exact = self.by_norm.get(folded)
        if exact and not _reserve(exact.name):
            return exact
        # A single token such as "Inter" is the start of several clubs. Do not guess.
        if " " not in folded:
            related = [
                club
                for club in self.clubs
                if not _reserve(club.name) and (_fold(club.name) == folded or _fold(club.name).startswith(folded))
            ]
            if len(related) != 1:
                return None
            return related[0]
        scored: list[tuple[float, EloClub]] = []
        for club in self.clubs:
            if _reserve(club.name):
                continue
            score = score_keys(folded, _fold(club.name))
            if score >= 0.93:
                scored.append((score, club))
        scored.sort(key=lambda item: -item[0])
        if not scored:
            return None
        if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.04:
            return None
        return scored[0][1]

    def history(self, club: EloClub) -> list[tuple[date, float]]:
        """Match-by-match Elo. Empty when both the API and the club page fail."""
        sources = [(f"https://clubelo.com/{club.slug}", f"{club.slug}.html")]
        if not ClubElo.api_down:
            sources.insert(0, (f"{API}/{club.slug}", f"{club.slug}.csv"))
        for url, name in sources:
            path = cache_path("clubelo", name)
            try:
                raw = _cached_get(url, path, max_age_hours=24 * 14, timeout=20)
            except Exception as exc:
                log.info("clubelo history %s missed: %s", club.slug, exc)
                continue
            if url.endswith(".csv") or raw[:1] != b"<":
                points = _history_from_csv(raw)
            else:
                points = parse_history_html(raw)
            if len(points) >= 5:
                return points
        return []


def _history_from_csv(raw: bytes) -> list[tuple[date, float]]:
    text = raw.decode("utf-8-sig", errors="replace")
    points: list[tuple[date, float]] = []
    for row in csv.DictReader(io.StringIO(text)):
        stamp = (row.get("From") or "")[:10]
        elo = row.get("Elo")
        if not stamp or elo in (None, ""):
            continue
        try:
            points.append((datetime.strptime(stamp, "%Y-%m-%d").date(), float(elo)))
        except ValueError:
            continue
    points.sort(key=lambda item: item[0])
    return points


def _load_table() -> list[EloClub]:
    today = date.today().isoformat()
    api_path = cache_path("clubelo", f"{today}.csv")
    try:
        raw = _cached_get(f"{API}/{today}", api_path, max_age_hours=18, timeout=8)
        if raw.lstrip()[:1] not in (b"<", b"{"):
            return parse_ratings_csv(raw)
        raise ValueError("ClubElo API returned a page, not a CSV")
    except Exception as exc:
        ClubElo.api_down = True
        log.info("clubelo API missed, using the public ranking: %s", exc)
    page = cache_path("clubelo", "ranking.html")
    raw = _cached_get(RANKING_URL, page, max_age_hours=18, timeout=30)
    return parse_ranking_html(raw)


def _cached_get(url: str, path, *, max_age_hours: float, timeout: float) -> bytes:
    fresh = read_fresh(path, max_age_hours)
    if fresh is not None:
        return fresh
    headers = {"User-Agent": "RDK-BETS/1.0 (sports probabilities)", "Accept": "*/*"}
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        response = client.get(url)
        response.raise_for_status()
        body = response.content
    if len(body) < 200:
        raise ValueError(f"{url} returned {len(body)} bytes")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    temporary.write_bytes(body)
    temporary.replace(path)
    return body
