"""Extra free data panels: prediction markets, sport-specific ratings, scanners.

Everything here is display-only unless it says otherwise: none of these numbers are
inputs to RDK AI yet, because they have not been through the out-of-sample test.
Each fetch is cached so the free sources are called a few times an hour at most.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import httpx

log = logging.getLogger("rdk.extras")
UA = {"User-Agent": "RDK-BETS/1.0", "Accept-Encoding": "gzip"}
_cache: dict[str, tuple[float, object]] = {}
MEMORY_GUARD_MB = 430
_lock = threading.Lock()


def _cached(name: str, ttl: float, fn):
    with _lock:
        hit = _cache.get(name)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    from app.memtrim import rss_mb

    if rss_mb() > MEMORY_GUARD_MB:
        # Optional panels never risk the 512 MB limit: serve the last copy or skip for now.
        return hit[1] if hit else {"error": "skipped for now to protect memory on the free server; try again in a few minutes"}
    try:
        value = fn()
    except Exception as exc:  # noqa: BLE001
        log.info("%s failed: %s", name, exc)
        value = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}
        if hit:  # keep serving the last good copy
            return hit[1]
    with _lock:
        _cache[name] = (time.time(), value)
    return value


def norm(name: str) -> str:
    s = unicodedata.normalize("NFD", str(name or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\b(fc|afc|cf|sc|ac|the|and|club|de|real|cd|ud|fk|sk|bk|if)\b|&|\.", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def same_team(a: str, b: str) -> bool:
    x, y = norm(a), norm(b)
    if not x or not y:
        return False
    if x == y or x in y or y in x:
        return True
    tx = [t for t in x.split() if len(t) >= 4]
    return any(t in y.split() for t in tx)


def wilson(hits: float, n: float, z: float = 1.96) -> tuple[float, float] | None:
    if not n:
        return None
    p = hits / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)


# ------------------------------------------------------------------ prediction markets
POLY_TAGS = ["nba", "nhl", "nfl", "mlb", "epl", "ucl", "la-liga", "serie-a", "bundesliga", "ligue-1"]


def polymarket() -> list[dict]:
    def fetch():
        rows = []
        now = datetime.now(timezone.utc)
        with httpx.Client(timeout=20, headers=UA) as c:
            for tag in POLY_TAGS:
                try:
                    # Server-side date window and small pages: the event objects are large,
                    # and the free instance only has 512 MB.
                    r = c.get("https://gamma-api.polymarket.com/events",
                              params={"tag_slug": tag, "closed": "false", "limit": 50,
                                      "end_date_min": (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                      "end_date_max": (now + timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%SZ")})
                    r.raise_for_status()
                    events = r.json()
                except Exception as exc:  # noqa: BLE001
                    log.info("polymarket %s: %s", tag, exc)
                    continue
                del r
                for e in events if isinstance(events, list) else []:
                    title = e.get("title") or ""
                    if " vs" not in title or " - " in title or "Series" in title:
                        continue
                    try:
                        end = datetime.fromisoformat((e.get("endDate") or "").replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    if end < now - timedelta(hours=3) or end > now + timedelta(days=10):
                        continue
                    for m in e.get("markets") or []:
                        if m.get("sportsMarketType") != "moneyline" or m.get("closed"):
                            continue
                        import json as _json

                        try:
                            names = _json.loads(m.get("outcomes") or "[]")
                            prices = [float(x) for x in _json.loads(m.get("outcomePrices") or "[]")]
                        except (ValueError, TypeError):
                            continue
                        if len(names) != len(prices) or not names or max(prices) >= 0.995:
                            continue
                        rows.append({"source": "Polymarket", "league": tag, "title": title, "start": e.get("endDate"),
                                     "question": m.get("question"), "outcomes": [{"name": n, "price": p} for n, p in zip(names, prices)],
                                     "volume": m.get("volumeNum") or m.get("volume"),
                                     "url": f"https://polymarket.com/event/{e.get('slug')}"})
                        break
                del events
        from app.memtrim import trim

        trim()
        return rows
    out = _cached("polymarket", 1200, fetch)
    return out if isinstance(out, list) else []


KALSHI_SERIES = ["KXNBAGAME", "KXNHLGAME", "KXNFLGAME", "KXEPLGAME", "KXUCLGAME", "KXLALIGAGAME", "KXSERIEAGAME", "KXBUNDESLIGAGAME"]


def kalshi() -> list[dict] | dict:
    def fetch():
        rows, errors = [], []
        with httpx.Client(timeout=20, headers=UA) as c:
            for series in KALSHI_SERIES:
                try:
                    r = c.get("https://api.elections.kalshi.com/trade-api/v2/markets",
                              params={"series_ticker": series, "status": "open", "limit": 200})
                    if r.status_code == 429:
                        errors.append("rate limited")
                        time.sleep(1.5)
                        continue
                    r.raise_for_status()
                except Exception as exc:  # noqa: BLE001
                    errors.append(type(exc).__name__)
                    continue
                for m in r.json().get("markets", []):
                    bid, ask = m.get("yes_bid"), m.get("yes_ask")
                    if bid is None or ask is None or not ask:
                        continue
                    rows.append({"source": "Kalshi", "series": series, "title": m.get("title"),
                                 "outcome": m.get("yes_sub_title"), "price": round((bid + ask) / 200, 4),
                                 "close": m.get("close_time") or m.get("expected_expiration_time"),
                                 "ticker": m.get("ticker")})
                time.sleep(0.4)
        if not rows and errors:
            raise RuntimeError(", ".join(sorted(set(errors))))
        return rows
    return _cached("kalshi", 1800, fetch)


def compare_prediction_markets(cands: list[dict]) -> dict:
    """Our win probability next to Polymarket/Kalshi prices for the same game."""
    winners = [c for c in cands if c.get("market") in ("Match winner", "Winner") and c.get("key") in ("home", "away")]
    rows = []
    for ev in polymarket():
        names = [o["name"] for o in ev["outcomes"]]
        for c in winners:
            if not (any(same_team(n, c["home"]) for n in names) and any(same_team(n, c["away"]) for n in names)):
                continue
            team = c["home"] if c["key"] == "home" else c["away"]
            price = next((o["price"] for o in ev["outcomes"] if same_team(o["name"], team)), None)
            if price is None:
                continue
            rows.append({"fixture_id": c.get("fixture_id"), "sport": c.get("sport"), "match": f"{c['home']} v {c['away']}",
                         "selection": team, "ours": round(c["probability"], 4), "market": "Polymarket",
                         "market_prob": price, "diff": round(c["probability"] - price, 4), "start": c.get("start_time"),
                         "url": ev.get("url")})
    k = kalshi()
    if isinstance(k, list):
        for m in k:
            for c in winners:
                title = m.get("title") or ""
                if not (same_team(c["home"], title) or c["home"].lower() in title.lower()) or not same_team(c["away"], title):
                    continue
                team = c["home"] if c["key"] == "home" else c["away"]
                if not same_team(m.get("outcome") or "", team):
                    continue
                rows.append({"fixture_id": c.get("fixture_id"), "sport": c.get("sport"), "match": f"{c['home']} v {c['away']}",
                             "selection": team, "ours": round(c["probability"], 4), "market": "Kalshi",
                             "market_prob": m["price"], "diff": round(c["probability"] - m["price"], 4), "start": c.get("start_time")})
    seen, uniq = set(), []
    for r in sorted(rows, key=lambda r: -abs(r["diff"])):
        key = (r["fixture_id"], r["selection"], r["market"])
        if key not in seen:
            seen.add(key)
            uniq.append(r)
    return {"rows": uniq[:80], "polymarket_events": len(polymarket()),
            "kalshi": (len(k) if isinstance(k, list) else k.get("error")),
            "note": "Prediction-market prices are crowd probabilities with no bookmaker margin. A big gap usually means "
                    "the crowd knows something (injury, line-up) the model doesn't."}


# ------------------------------------------------------------------ NHL possession
def nhl_possession() -> dict:
    def fetch():
        now = datetime.now(timezone.utc)
        start = now.year if now.month >= 9 else now.year - 1
        season = f"{start}{start + 1}"
        r = httpx.get("https://api.nhle.com/stats/rest/en/team/percentages", headers=UA, timeout=20,
                      params={"cayenneExp": f"seasonId={season} and gameTypeId=2"})
        r.raise_for_status()
        teams = [{"team": t["teamFullName"], "gp": t.get("gamesPlayed"), "corsi_pct": t.get("satPct"),
                  "fenwick_pct": t.get("usatPct"), "corsi_close_pct": t.get("satPctClose"),
                  "pdo": t.get("shootingPlusSavePct5v5"), "goals_for_pct": t.get("goalsForPct")}
                 for t in r.json().get("data", [])]
        teams.sort(key=lambda t: -(t["corsi_pct"] or 0))
        return {"season": season, "teams": teams, "source": "api.nhle.com (official NHL stats)",
                "note": "Corsi = share of all shot attempts at 5v5; Fenwick = unblocked attempts. PDO far above 1.000 tends to fall back."}
    return _cached("nhl_possession", 6 * 3600, fetch)


# ------------------------------------------------------------------ NBA four factors
def nba_four_factors() -> dict:
    def fetch():
        teams = []
        with httpx.Client(timeout=15, headers=UA) as c:
            standings = {}
            try:
                s = c.get("https://site.api.espn.com/apis/v2/sports/basketball/nba/standings").json()
                for conf in s.get("children", []):
                    for e in conf.get("standings", {}).get("entries", []):
                        st = {x["name"]: x.get("value") for x in e.get("stats", [])}
                        standings[e["team"]["id"]] = st
            except Exception as exc:  # noqa: BLE001
                log.info("nba standings: %s", exc)
            ids = list(standings) or [str(i) for i in range(1, 31)]
            for tid in ids:
                try:
                    d = c.get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{tid}/statistics").json()
                except Exception:  # noqa: BLE001
                    continue
                cats = {cat["name"]: {x["name"]: x.get("value") for x in cat.get("stats", [])}
                        for cat in d.get("results", {}).get("stats", {}).get("categories", [])}
                o = cats.get("offensive", {})
                gp = (cats.get("general", {}) or {}).get("gamesPlayed") or 0
                fga, fgm, tpm = o.get("fieldGoalsAttempted"), o.get("fieldGoalsMade"), o.get("threePointFieldGoalsMade")
                fta, tov, orb = o.get("freeThrowsAttempted"), o.get("turnovers"), o.get("offensiveRebounds")
                if not (gp and fga):
                    continue
                poss = fga - orb + tov + 0.44 * fta
                st = standings.get(tid, {})
                pf, pa = st.get("avgPointsFor"), st.get("avgPointsAgainst")
                per_game_poss = poss / gp
                teams.append({
                    "team": (d.get("team") or {}).get("displayName") or tid,
                    "gp": int(gp), "efg": round((fgm + 0.5 * tpm) / fga, 3), "tov_pct": round(tov / (fga + 0.44 * fta + tov), 3),
                    "orb_pg": round(orb / gp, 1), "ft_rate": round(fta / fga, 3), "pace": round(per_game_poss, 1),
                    "off_rtg": round(pf / per_game_poss * 100, 1) if pf else None,
                    "def_rtg": round(pa / per_game_poss * 100, 1) if pa else None,
                    "net_rtg": round((pf - pa) / per_game_poss * 100, 1) if pf and pa else None,
                })
        teams.sort(key=lambda t: -(t["net_rtg"] if t["net_rtg"] is not None else -99))
        return {"teams": teams, "source": "ESPN team statistics (season to date)",
                "note": "Dean Oliver's four factors (offence): eFG%, turnover %, offensive rebounds, free-throw rate. "
                        "Pace = possessions per game (estimated); ratings per 100 possessions. Defensive ratings use the same "
                        "possession estimate, so treat small gaps as noise."}
    return _cached("nba_four_factors", 12 * 3600, fetch)


# ------------------------------------------------------------------ MLB starters (FIP) and park factors
FIP_CONSTANT = 3.15


def mlb_starters(hub=None) -> dict:
    def fetch():
        today = datetime.now(timezone.utc).date()
        r = httpx.get("https://statsapi.mlb.com/api/v1/schedule", headers=UA, timeout=20, params={
            "sportId": 1, "hydrate": "probablePitcher", "startDate": today.isoformat(),
            "endDate": (today + timedelta(days=3)).isoformat()})
        r.raise_for_status()
        games = []
        with httpx.Client(timeout=15, headers=UA) as c:
            for day in r.json().get("dates", []):
                for g in day.get("games", []):
                    row = {"date": g.get("gameDate"), "home": g["teams"]["home"]["team"]["name"],
                           "away": g["teams"]["away"]["team"]["name"], "venue": (g.get("venue") or {}).get("name")}
                    for side in ("home", "away"):
                        p = g["teams"][side].get("probablePitcher")
                        if not p:
                            continue
                        try:
                            s = c.get(f"https://statsapi.mlb.com/api/v1/people/{p['id']}/stats",
                                      params={"stats": "season", "group": "pitching"}).json()
                            st = s["stats"][0]["splits"][0]["stat"]
                            ip = float(str(st.get("inningsPitched", "0")).replace(".1", ".333").replace(".2", ".667"))
                            fip = ((13 * st["homeRuns"] + 3 * (st["baseOnBalls"] + st.get("hitByPitch", 0)) - 2 * st["strikeOuts"]) / ip
                                   + FIP_CONSTANT) if ip else None
                        except Exception:  # noqa: BLE001
                            fip, st = None, {}
                        row[f"{side}_pitcher"] = p.get("fullName")
                        row[f"{side}_fip"] = round(fip, 2) if fip else None
                        row[f"{side}_era"] = st.get("era") if st else None
                    games.append(row)
        return {"games": games, "note": "No MLB games in the next 3 days (off-season)." if not games else
                "FIP = (13·HR + 3·(BB+HBP) − 2·K) / IP + 3.15: pitching with luck on balls in play removed.",
                "source": "statsapi.mlb.com"}
    out = dict(_cached("mlb_starters", 3 * 3600, fetch))
    out["park_factors"] = mlb_park_factors(hub) if hub is not None else []
    return out


def mlb_park_factors(hub) -> list[dict]:
    """Runs per game at each team's home park vs in its away games, from the loaded results (last 3 seasons)."""
    def fetch():
        sport = hub.get("baseball") if hub else None
        games = getattr(sport, "games", None) or getattr(sport, "matches", None) or []
        cutoff = datetime.now(timezone.utc).date() - timedelta(days=3 * 365)
        home_runs, away_runs = defaultdict(list), defaultdict(list)
        for g in games:
            d = getattr(g, "date", None) if not isinstance(g, dict) else g.get("date")
            if hasattr(d, "date"):
                d = d.date()
            if d is None or (hasattr(d, "year") and d < cutoff):
                continue
            h = getattr(g, "home", None) if not isinstance(g, dict) else g.get("home")
            a = getattr(g, "away", None) if not isinstance(g, dict) else g.get("away")
            hs = getattr(g, "home_score", None) if not isinstance(g, dict) else g.get("hg", g.get("hs"))
            as_ = getattr(g, "away_score", None) if not isinstance(g, dict) else g.get("ag", g.get("as"))
            if None in (h, a, hs, as_):
                continue
            total = float(hs) + float(as_)
            home_runs[h].append(total)
            away_runs[a].append(total)
        rows = []
        for team, totals in home_runs.items():
            aw = away_runs.get(team) or []
            if len(totals) < 60 or len(aw) < 60:
                continue
            pf = (sum(totals) / len(totals)) / (sum(aw) / len(aw))
            rows.append({"team": team, "park_factor": round(pf, 3), "home_games": len(totals)})
        rows.sort(key=lambda r: -r["park_factor"])
        return rows
    out = _cached("mlb_parks", 24 * 3600, fetch)
    return out if isinstance(out, list) else []


# ------------------------------------------------------------------ F1 (Jolpica)
def f1() -> dict:
    def fetch():
        with httpx.Client(timeout=20, headers=UA) as c:
            standings = c.get("https://api.jolpi.ca/ergast/f1/current/driverstandings.json").json()
            nxt = c.get("https://api.jolpi.ca/ergast/f1/current/next.json").json()
            last = c.get("https://api.jolpi.ca/ergast/f1/current/last/results.json").json()
        lists = standings["MRData"]["StandingsTable"]["StandingsLists"]
        drivers = []
        for d in (lists[0]["DriverStandings"] if lists else []):
            drv = d["Driver"]
            drivers.append({"pos": int(d["position"]), "driver": f"{drv['givenName']} {drv['familyName']}",
                            "team": (d.get("Constructors") or [{}])[0].get("name"), "points": float(d["points"]),
                            "wins": int(d["wins"])})
        # Form-based win chances: softmax of points per round (display only, not backtested).
        rounds = int(lists[0]["round"]) if lists else 1
        if drivers:
            scores = [d["points"] / max(rounds, 1) for d in drivers]
            temp = 4.0
            ex = [math.exp(s / temp) for s in scores]
            tot = sum(ex)
            for d, e in zip(drivers, ex):
                d["win_chance"] = round(e / tot, 3)
        races = nxt["MRData"]["RaceTable"]["Races"]
        last_races = last["MRData"]["RaceTable"]["Races"]
        return {"season": lists[0]["season"] if lists else None, "round": rounds, "drivers": drivers,
                "next_race": ({"name": races[0]["raceName"], "date": races[0]["date"], "circuit": races[0]["Circuit"]["circuitName"]} if races else None),
                "last_winner": (f"{last_races[0]['Results'][0]['Driver']['givenName']} {last_races[0]['Results'][0]['Driver']['familyName']}"
                                f" · {last_races[0]['raceName']}" if last_races else None),
                "source": "Jolpica (Ergast-compatible, free)",
                "note": "Win chances are a simple form model (points per race), not a validated prediction."}
    return _cached("f1", 6 * 3600, fetch)


# ------------------------------------------------------------------ steam / reverse line movement
def line_moves(hours: float = 48) -> dict:
    """Steam = several books shortening the same price fast; 'sharp vs soft' = Pinnacle moving
    against the soft books (our free stand-in for reverse line movement, which needs ticket
    counts nobody publishes for free)."""
    from app import storage

    rows = storage.snapshot_series(hours)
    if not rows:
        return {"steam": [], "reverse": [], "snapshots": 0,
                "note": "No odds history yet: snapshots build up every 30 minutes once the Odds API key and database are on."}
    series = defaultdict(list)
    for fid, sport, market, sel, book, price, at in rows:
        series[(fid, market, sel, book)].append((at, float(price), sport))
    by_sel = defaultdict(dict)
    for (fid, market, sel, book), pts in series.items():
        if len(pts) < 2:
            continue
        first, last = pts[0][1], pts[-1][1]
        by_sel[(fid, market, sel, pts[0][2])][book] = (first, last, pts[-1][0])
    steam, reverse = [], []
    for (fid, market, sel, sport), books in by_sel.items():
        moves = {b: (l - f) / f for b, (f, l, _) in books.items() if f}
        shorter = [b for b, m in moves.items() if m <= -0.05]
        if len(shorter) >= 2:
            steam.append({"fixture_id": fid, "sport": sport, "market": market, "selection": sel, "books": len(shorter),
                          "avg_move": round(sum(moves[b] for b in shorter) / len(shorter), 4)})
        pin = moves.get("pinnacle")
        soft = [m for b, m in moves.items() if b != "pinnacle"]
        if pin is not None and soft:
            soft_avg = sum(soft) / len(soft)
            if pin <= -0.03 and soft_avg >= 0.0 or pin >= 0.03 and soft_avg <= 0.0:
                reverse.append({"fixture_id": fid, "sport": sport, "market": market, "selection": sel,
                                "pinnacle_move": round(pin, 4), "soft_move": round(soft_avg, 4)})
    steam.sort(key=lambda r: r["avg_move"])
    reverse.sort(key=lambda r: r["pinnacle_move"])
    return {"steam": steam[:50], "reverse": reverse[:50], "snapshots": len(rows),
            "note": "Moves are from the first to the latest snapshot in the last 48 hours."}


# ------------------------------------------------------------------ market scanners
SCANNER_MARKETS = {
    "corners": ("Corners",), "cards": ("Cards",), "first_half": ("First half goals",), "second_half": ("Second half goals",),
    "asian_handicap": ("Asian handicap",), "over_under": ("Goals 1.5", "Goals 2.5", "Goals 3.5"),
}


def scanners(cands: list[dict], threshold: float = 0.70, report: dict | None = None) -> dict:
    report = report or {}
    extra = report.get("extra_markets") or {}
    out = {}
    for name, markets in SCANNER_MARKETS.items():
        rows = [c for c in cands if c.get("market") in markets and c["probability"] >= threshold]
        rows.sort(key=lambda c: -c["probability"])
        out[name] = rows[:40]
    bt = {}
    for key, v in extra.items():
        m = v.get("model") or {}
        bt[key] = {"hit_rate_70": m.get("hit_rate_70"), "picks_70": m.get("picks_70"), "log_loss": m.get("log_loss"),
                   "baseline_log_loss": (v.get("baseline") or {}).get("log_loss"), "kept": v.get("kept"),
                   "interval_70": wilson((m.get("hit_rate_70") or 0) * (m.get("picks_70") or 0), m.get("picks_70") or 0)}
    return {"threshold": threshold, "scanners": out, "backtest": bt}


def pick_interval(c: dict, report: dict) -> tuple[float, float] | None:
    """95% interval on the backtest hit rate of picks like this one (market, 70%+ band)."""
    market = c.get("market")
    key = {"Match winner": "result", "Goals 1.5": "over15", "Goals 2.5": "over25", "Both teams to score": "btts"}.get(market)
    if key and isinstance(report.get(key), dict):
        r = report[key]
        side = r.get("either_side_70") or {}
        n = side.get("picks") or r.get("picks_70") or 0
        hit = side.get("hit_rate") if side else r.get("hit_rate_70")
        return wilson((hit or 0) * n, n)
    if market == "Double chance":
        dc = report.get("double_chance_70") or {}
        return wilson(dc.get("hits") or 0, dc.get("picks") or 0)
    return None
