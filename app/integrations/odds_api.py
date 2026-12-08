"""The Odds API (ODDS_API_KEY): Pinnacle sharp prices, soft-book prices, Asian handicap and totals.

Free plan = 500 credits a month. One call for one league with markets h2h,spreads,totals and a
bookmaker list of up to 10 books costs 3 credits. The refresher spreads what is left of the
month evenly over the remaining days and refreshes the stalest league first, so it never runs dry.
"""

from __future__ import annotations

import calendar
import logging
import os
import threading
import time
from datetime import datetime, timezone

import httpx

from app import storage

log = logging.getLogger("rdk.odds_api")
_lock = threading.Lock()
BOOKS = "pinnacle,bet365,williamhill,unibet_eu,betfair_ex_eu,marathonbet,onexbet,sport888,betsson,nordicbet"
COST = 3
RESERVE = 15
LEAGUES = {
    # Odds API sport key -> (app sport id, competition code used in the app)
    "soccer_epl": ("football", "E0"),
    "soccer_spain_la_liga": ("football", "SP1"),
    "soccer_italy_serie_a": ("football", "I1"),
    "soccer_germany_bundesliga": ("football", "D1"),
    "soccer_france_ligue_one": ("football", "F1"),
    "soccer_uefa_champs_league": ("football", "UCL"),
    "soccer_efl_champ": ("football", "E1"),
    "basketball_nba": ("basketball", "nba"),
}
MIN_AGE_HOURS = 8


def enabled() -> bool:
    return bool(os.environ.get("ODDS_API_KEY", "").strip())


def _state() -> dict:
    return storage.read("odds_api_state.json", {"remaining": None, "used": None, "fetched": {}, "day": None, "day_spent": 0, "error": None})


def daily_budget(st: dict) -> int:
    now = datetime.now(timezone.utc)
    remaining = st.get("remaining")
    if remaining is None:
        remaining = 500
    days_left = calendar.monthrange(now.year, now.month)[1] - now.day + 1
    return max(0, int((remaining - RESERVE) / max(days_left, 1)))


def refresh(force_league: str | None = None) -> dict:
    """Refresh at most one league per call, within the daily credit budget."""
    if not enabled():
        return {"enabled": False}
    with _lock:
        st = _state()
        today = datetime.now(timezone.utc).date().isoformat()
        if st.get("day") != today:
            st["day"], st["day_spent"] = today, 0
        budget = daily_budget(st)
        if st["day_spent"] + COST > max(budget, 0) and not force_league:
            return {"enabled": True, "skipped": "daily credit budget used", "budget": budget, **_public(st)}
        now = time.time()
        order = sorted(LEAGUES, key=lambda k: st["fetched"].get(k, 0))
        league = force_league or next((k for k in order if now - st["fetched"].get(k, 0) > MIN_AGE_HOURS * 3600), None)
        if not league:
            return {"enabled": True, "skipped": "all leagues fresh", **_public(st)}
        try:
            r = httpx.get(f"https://api.the-odds-api.com/v4/sports/{league}/odds", timeout=25, params={
                "apiKey": os.environ["ODDS_API_KEY"].strip(), "bookmakers": BOOKS, "markets": "h2h,spreads,totals",
                "oddsFormat": "decimal", "dateFormat": "iso"})
            st["remaining"] = _int(r.headers.get("x-requests-remaining"), st.get("remaining"))
            st["used"] = _int(r.headers.get("x-requests-used"), st.get("used"))
            r.raise_for_status()
            events = r.json()
            st["fetched"][league] = now
            st["day_spent"] += _int(r.headers.get("x-requests-last"), COST) or COST
            st["error"] = None
            store = storage.read("odds_api_events.json", {})
            store[league] = {"at": now, "events": [_compact(e) for e in events]}
            storage.write("odds_api_events.json", store)
            _snapshot(league, events)
        except Exception as exc:  # noqa: BLE001
            # Never include the key: httpx errors show the URL, so strip the query.
            st["error"] = type(exc).__name__ + ": " + str(exc).split("?")[0][:120]
            log.info("odds api failed: %s", st["error"])
        storage.write("odds_api_state.json", st)
        return {"enabled": True, "league": league, **_public(st)}


def _int(v, default):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _public(st: dict) -> dict:
    return {"credits_remaining": st.get("remaining"), "credits_used": st.get("used"), "spent_today": st.get("day_spent"),
            "budget_today": daily_budget(st), "error": st.get("error"),
            "leagues_fetched": {k: datetime.fromtimestamp(v, timezone.utc).isoformat(timespec="minutes") for k, v in st.get("fetched", {}).items()}}


def status() -> dict:
    if not enabled():
        return {"enabled": False}
    return {"enabled": True, **_public(_state())}


def _compact(e: dict) -> dict:
    books = {}
    for b in e.get("bookmakers", []):
        mk = {}
        for m in b.get("markets", []):
            mk[m["key"]] = [(o.get("name"), o.get("price"), o.get("point")) for o in m.get("outcomes", [])]
        books[b["key"]] = mk
    return {"id": e.get("id"), "home": e.get("home_team"), "away": e.get("away_team"), "start": e.get("commence_time"), "books": books}


def _snapshot(league: str, events: list[dict]) -> None:
    rows = []
    sport = LEAGUES[league][0]
    for e in events:
        fid = f"oa_{e.get('id')}"
        for b in e.get("bookmakers", []):
            for m in b.get("markets", []):
                for o in m.get("outcomes", []):
                    sel = o.get("name", "") + (f" {o['point']:+g}" if o.get("point") is not None else "")
                    if o.get("price"):
                        rows.append((fid, sport, m["key"], sel, b["key"], float(o["price"])))
    storage.add_snapshots(rows)


def events() -> list[dict]:
    out = []
    for league, block in storage.read("odds_api_events.json", {}).items():
        sport, comp = LEAGUES.get(league, (None, None))
        for e in block.get("events", []):
            out.append({**e, "league_key": league, "sport": sport, "competition": comp})
    return out


def summarise(e: dict) -> dict:
    """Pinnacle (sharp) vs best soft price per outcome, plus handicap and total lines."""
    books = e.get("books", {})
    out = {"h2h": {}, "spreads": [], "totals": []}
    for key, mk in books.items():
        for name, price, _ in mk.get("h2h", []):
            row = out["h2h"].setdefault(name, {"pinnacle": None, "best": None, "best_book": None, "prices": {}})
            row["prices"][key] = price
            if key == "pinnacle":
                row["pinnacle"] = price
            elif price and (row["best"] is None or price > row["best"]):
                row["best"], row["best_book"] = price, key
        for mkey in ("spreads", "totals"):
            for name, price, point in mk.get(mkey, []):
                out[mkey].append({"book": key, "name": name, "price": price, "point": point})
    pin = [v["pinnacle"] for v in out["h2h"].values()]
    if pin and all(pin):
        inv = [1 / p for p in pin]
        tot = sum(inv)
        for (name, row), p in zip(out["h2h"].items(), inv):
            row["sharp_prob"] = round(p / tot, 4)
    return out


def arbitrage(min_profit: float = 0.0) -> list[dict]:
    """Sure bets: best price per outcome across books whose implied total is under 100%."""
    found = []
    for e in events():
        s = summarise(e)
        h2h = s["h2h"]
        if len(h2h) < 2:
            continue
        best = {n: max(r["prices"].items(), key=lambda kv: kv[1] or 0) for n, r in h2h.items()}
        total = sum(1 / p for _, p in best.values() if p)
        if total and total < 1 - min_profit:
            found.append({"match": f"{e['home']} v {e['away']}", "start": e["start"], "market": "Match result",
                          "legs": [{"selection": n, "book": b, "odds": p, "stake_share": round((1 / p) / total, 4)} for n, (b, p) in best.items()],
                          "profit": round(1 / total - 1, 4)})
        # Two-way totals: over at one book, under at another, same line.
        lines = {}
        for t in s["totals"]:
            lines.setdefault(t["point"], {}).setdefault(t["name"], []).append((t["price"], t["book"]))
        for point, sides in lines.items():
            if "Over" in sides and "Under" in sides:
                po, bo = max(sides["Over"]); pu, bu = max(sides["Under"])
                tot = 1 / po + 1 / pu
                if tot < 1 - min_profit:
                    found.append({"match": f"{e['home']} v {e['away']}", "start": e["start"], "market": f"Total {point}",
                                  "legs": [{"selection": f"Over {point}", "book": bo, "odds": po}, {"selection": f"Under {point}", "book": bu, "odds": pu}],
                                  "profit": round(1 / tot - 1, 4)})
    return sorted(found, key=lambda x: -x["profit"])


def middles(max_cost: float = 0.06) -> list[dict]:
    """Totals middles: Over a lower line at one book and Under a higher line at another."""
    found = []
    for e in events():
        s = summarise(e)
        overs = [t for t in s["totals"] if t["name"] == "Over" and t["price"]]
        unders = [t for t in s["totals"] if t["name"] == "Under" and t["price"]]
        best = None
        for o in overs:
            for u in unders:
                if u["point"] is not None and o["point"] is not None and u["point"] > o["point"]:
                    cost = 1 - (1 / (1 / o["price"] + 1 / u["price"]))
                    if cost <= max_cost and (best is None or (u["point"] - o["point"]) > best["window"]):
                        best = {"match": f"{e['home']} v {e['away']}", "start": e["start"], "window": u["point"] - o["point"],
                                "over": o, "under": u, "worst_case_loss": round(cost, 4)}
        if best:
            found.append(best)
    return sorted(found, key=lambda x: (-x["window"], x["worst_case_loss"]))
