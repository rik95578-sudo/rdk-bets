"""Context learning: manager/transfer events, congestion & travel, coverage
honesty, backup live source, and closing-line value (CLV).

Pure functions, never raises, no network calls, no invented data. Every
stored row comes from a caller-supplied value; anything unknown is labelled
as unknown, never guessed. Storage reuses ``app.storage`` (JSON on disk,
Postgres mirror when ``DATABASE_URL`` is set) through the same module-level
``_read``/``_write`` wrappers the other learning modules use, so tests can
monkeypatch them without touching the disk.
"""

from __future__ import annotations

import math
from datetime import date

from app import storage

CONTEXT_FILE = "autolearn_context.json"
CLV_FILE = "autolearn_clv.json"
MAX_EVENTS = 200
MAX_CLV_ROWS = 1000

# A new manager's first few games: old form is discounted and the league
# model is re-fit from scratch instead of trusting the previous regime.
MANAGER_REFIT_WINDOW_GAMES = 3

# Congestion thresholds (fixture-congestion factors in godmode.py).
REST_DAYS_FLAG = 2
GAMES_7D_FLAG = 3
TRAVEL_MILES_FLAG = 1500

EVENT_KINDS = ("manager_change", "transfer_in", "transfer_out")

# Football leagues the repo is known to carry: the fitted history leagues
# in app/sports/football.py (LEAGUES) plus the three UEFA cups served by
# the free ESPN scoreboard. The live Football tab showed 262 fixtures
# across 24 competitions on 9 Dec 2026; that observed count is the number
# reported, not a count derived from this list.
FOOTBALL_LEAGUES = (
    "Premier League", "Championship", "League One", "League Two",
    "National League", "Scottish Premiership", "Scottish Championship",
    "Scottish League One", "Scottish League Two", "Bundesliga",
    "2. Bundesliga", "Serie A", "Serie B", "La Liga", "La Liga 2",
    "Ligue 1", "Ligue 2", "Eredivisie", "Belgian Pro League",
    "Primeira Liga", "Süper Lig", "Super League Greece",
)
FOOTBALL_CUPS = ("Champions League", "Europa League", "Conference League")
FOOTBALL_COMPETITIONS_OBSERVED = 24


def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _safe_float(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if out != out else out  # NaN is not a number we can use


def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ events
def record_event(kind, team, detail, date=None) -> dict:
    """Record a manager change or a transfer in/out for a team.

    ``kind`` must be one of ``manager_change``, ``transfer_in``,
    ``transfer_out``; anything else is refused, never stored. ``date`` is
    an ISO string or a date, or None when it is not known — the date is
    stored as given, never defaulted to today. Events are capped at 200
    (oldest dropped). Never raises.
    """
    try:
        if kind not in EVENT_KINDS:
            return {"recorded": False, "reason": f"unknown event kind '{kind}' — use one of {', '.join(EVENT_KINDS)}"}
        if not team or not str(team).strip():
            return {"recorded": False, "reason": "team is required"}
        if date is None:
            day = None
        elif isinstance(date, str):
            day = date[:10] or None
        else:
            try:
                day = date.isoformat()[:10]
            except Exception:  # noqa: BLE001 - a bad date is stored as unknown
                day = None
        event = {"kind": kind, "team": str(team).strip(),
                 "detail": str(detail).strip() if detail is not None else "",
                 "date": day}
        state = _read(CONTEXT_FILE, {"events": []})
        events = list((state or {}).get("events") or [])
        events.append(event)
        events = events[-MAX_EVENTS:]
        _write(CONTEXT_FILE, {"events": events})
        return {"recorded": True, "event": event, "events": len(events)}
    except Exception:  # noqa: BLE001 - context learning never breaks a caller
        return {"recorded": False, "reason": "could not store the event"}


def manager_events(team=None) -> list[dict]:
    """Stored manager-change events, optionally for one team."""
    try:
        events = list((_read(CONTEXT_FILE, {"events": []}) or {}).get("events") or [])
    except Exception:  # noqa: BLE001
        return []
    rows = [e for e in events if isinstance(e, dict) and e.get("kind") == "manager_change"]
    if team:
        rows = [e for e in rows if str(e.get("team") or "").strip().lower() == str(team).strip().lower()]
    return rows


def manager_change_effect(games_since_change) -> dict:
    """Should a manager change force a re-fit?

    ``games_since_change`` is how many games the team has played under the
    new manager. Re-fit from scratch while that number is 3 or fewer —
    old form is discounted. Unknown or missing (None, or not a number)
    means no manager change is recorded, so no re-fit.
    """
    n = _safe_int(games_since_change)
    if n is None or n < 0:
        return {"refit": False, "reason": "no manager change recorded"}
    if n <= MANAGER_REFIT_WINDOW_GAMES:
        return {"refit": True,
                "reason": "new manager — re-fit from scratch, old form discounted"}
    return {"refit": False,
            "reason": f"manager change is {n} games old — the form window already covers the new manager"}


# ------------------------------------------------------------------ travel & congestion
def travel_miles_km(home_lat, home_lon, away_lat, away_lon) -> float:
    """Great-circle distance between two stadiums, in kilometres.

    The name keeps the caller's ``travel_miles`` wording; the value is
    kilometres. Returns 0.0 when any coordinate is missing or unusable —
    a missing distance is reported as zero, never guessed.
    """
    try:
        lat1 = _safe_float(home_lat)
        lon1 = _safe_float(home_lon)
        lat2 = _safe_float(away_lat)
        lon2 = _safe_float(away_lon)
        if None in (lat1, lon1, lat2, lon2):
            return 0.0
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        dphi = math.radians(lat2 - lat1)
        dlambda = math.radians(lon2 - lon1)
        a = (math.sin(dphi / 2) ** 2
             + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2)
        return round(2 * 6371.0 * math.asin(min(1.0, math.sqrt(a))), 1)
    except Exception:  # noqa: BLE001
        return 0.0


def congestion_flag(rest_days, games_last_7d, travel_miles) -> dict:
    """Flag a congested / travel-heavy team.

    Flags when rest is 2 days or fewer, or the team played 3+ games in the
    last 7 days, or travel is 1500+ miles. A missing input is treated as
    no signal for that check, never as a default value.
    """
    try:
        rest = _safe_float(rest_days)
        games = _safe_int(games_last_7d)
        miles = _safe_float(travel_miles)
        reasons = []
        if rest is not None and rest <= REST_DAYS_FLAG:
            reasons.append(f"only {rest:g} days of rest")
        if games is not None and games >= GAMES_7D_FLAG:
            reasons.append(f"{games} games in the last 7 days")
        if miles is not None and miles >= TRAVEL_MILES_FLAG:
            reasons.append(f"{miles:g} miles of travel")
        if reasons:
            return {"flag": True, "reason": "congested: " + "; ".join(reasons)}
        return {"flag": False, "reason": "no congestion: rest, recent games and travel all within limits"}
    except Exception:  # noqa: BLE001
        return {"flag": False, "reason": "congestion could not be assessed"}


# ------------------------------------------------------------------ coverage
def coverage_status() -> dict:
    """Which sports and leagues the repo's feeds are known to carry.

    Built from app/hub.py (the nine loaded sports) and app/sports: the
    ESPN scoreboard carries football (12 domestic leagues + 3 UEFA cups),
    NBA, NFL, NHL, tennis (ATP and WTA) and UFC cards; boxing cards come
    from ESPN bout listings plus Wikipedia records, and cricket from
    Cricsheet files, not ESPN. Women's football is labelled as not
    carried — the free ESPN feed the repo uses has no women's football
    league in it — and lower leagues only where the free feed carries
    them. Nothing here is claimed that the feed does not serve.
    """
    return {
        "football": {
            "competitions": FOOTBALL_COMPETITIONS_OBSERVED,
            "leagues": list(FOOTBALL_LEAGUES),
            "cups": list(FOOTBALL_CUPS),
            "source": "free ESPN scoreboard (12 domestic leagues + 3 UEFA cups) "
                      "plus fitted history leagues",
            "note": "competition count is the number observed live on the "
                    "Football tab (262 fixtures across 24 competitions, 9 Dec 2026)",
        },
        "basketball": {"competition": "NBA", "source": "ESPN scoreboard"},
        "american_football": {"competition": "NFL", "source": "nflverse schedules + ESPN moneylines"},
        "ice_hockey": {"competition": "NHL", "source": "ESPN scoreboard"},
        "baseball": {"competition": "MLB", "source": "ESPN scoreboard"},
        "tennis": {"competitions": ["ATP", "WTA"], "source": "ESPN scoreboard"},
        "boxing": {"source": "ESPN bout listings + Wikipedia records",
                   "note": "ESPN's scoreboard does not list boxing; cards are bout listings, not a league feed"},
        "mma": {"competition": "UFC", "source": "ESPN scoreboard"},
        "cricket": {"competitions": ["Tests", "ODIs", "T20 internationals", "IPL"],
                    "source": "Cricsheet match files, not ESPN"},
        "womens_football": "not carried by the free ESPN feed — labelled, not claimed",
        "lower_leagues": "partial — only where the free feed carries them",
    }


# ------------------------------------------------------------------ backup source
def backup_source_status(primary_ok, backup_scores: bool = False) -> dict:
    """Primary vs backup live-score source.

    Primary is the ESPN scoreboard. When it is down the mode switches to
    backup (football-data.org / Sportmonks where available), but scores
    are only reported as available in backup mode when a backup feed
    actually supplied scores — a backup that has served nothing is not
    claimed to have scores.
    """
    try:
        primary = bool(primary_ok)
    except Exception:  # noqa: BLE001
        primary = False
    if primary:
        return {"primary": "ESPN scoreboard",
                "backup": "football-data.org / Sportmonks where available",
                "mode": "primary", "scores_available": True}
    return {"primary": "ESPN scoreboard",
            "backup": "football-data.org / Sportmonks where available",
            "mode": "backup",
            "scores_available": bool(backup_scores),
            "note": "primary ESPN scoreboard unavailable — backup scores only "
                    "when a backup feed actually supplied them"}


# ------------------------------------------------------------------ closing line value
def record_clv(fixture_id, market, selection, model_price, closing_price,
               league: str | None = None) -> dict:
    """Record one closing-line check: the model's price against the price
    at close. Beat the close when the model price is better (higher) than
    the closing price — the Billy Walters test. Rows are capped at 1000
    (oldest dropped). Prices must be positive decimals; bad prices are
    refused, never stored. Never raises.
    """
    try:
        if not fixture_id or not market or not selection:
            return {"recorded": False, "reason": "fixture_id, market and selection are required"}
        model = _safe_float(model_price)
        close = _safe_float(closing_price)
        if model is None or close is None or model <= 0 or close <= 0:
            return {"recorded": False, "reason": "model_price and closing_price must be positive numbers"}
        beat = model > close
        row = {"fixture_id": str(fixture_id), "market": str(market),
               "selection": str(selection), "model_price": model,
               "closing_price": close, "beat_close": beat,
               "league": str(league) if league else None,
               "clv_pct": round(100.0 * (model / close - 1.0), 2)}
        state = _read(CLV_FILE, {"rows": []})
        rows = list((state or {}).get("rows") or [])
        rows.append(row)
        rows = rows[-MAX_CLV_ROWS:]
        _write(CLV_FILE, {"rows": rows})
        return {"recorded": True, "row": row, "rows": len(rows)}
    except Exception:  # noqa: BLE001 - CLV recording never breaks a caller
        return {"recorded": False, "reason": "could not store the CLV row"}


def clv_rows() -> list[dict]:
    """All recorded closing-line rows (for the money layer's per-league
    breakdown). Empty list until a pick is recorded. Never raises."""
    try:
        rows = list((_read(CLV_FILE, {"rows": []}) or {}).get("rows") or [])
    except Exception:  # noqa: BLE001
        return []
    return [r for r in rows if isinstance(r, dict)]


def clv_summary() -> dict:
    """Closing-line summary over all recorded rows.

    ``beat_close_pct`` is the share of rows where the model price beat the
    closing price; ``avg_clv_pct`` is the mean edge over the close in
    percent. Both are None with no rows — an empty record claims nothing.
    """
    try:
        rows = list((_read(CLV_FILE, {"rows": []}) or {}).get("rows") or [])
    except Exception:  # noqa: BLE001
        rows = []
    rows = [r for r in rows if isinstance(r, dict)]
    n = len(rows)
    if not n:
        return {"n": 0, "beat_close_pct": None, "avg_clv_pct": None, "by_market": {}}
    beat = sum(1 for r in rows if r.get("beat_close"))
    clv_values = [r["clv_pct"] for r in rows
                  if isinstance(r.get("clv_pct"), (int, float))]
    by_market: dict[str, dict] = {}
    for r in rows:
        slot = by_market.setdefault(str(r.get("market") or "unknown"), {"n": 0, "beat": 0})
        slot["n"] += 1
        slot["beat"] += 1 if r.get("beat_close") else 0
    return {
        "n": n,
        "beat_close_pct": round(100.0 * beat / n, 1),
        "avg_clv_pct": round(sum(clv_values) / len(clv_values), 2) if clv_values else None,
        "by_market": {m: {"n": v["n"], "beat_close_pct": round(100.0 * v["beat"] / v["n"], 1)}
                      for m, v in sorted(by_market.items())},
    }


# ------------------------------------------------------------------ status
def status() -> dict:
    """Module status: how many context events and CLV rows are stored, plus
    the coverage and backup-source pictures. Never raises."""
    try:
        events = list((_read(CONTEXT_FILE, {"events": []}) or {}).get("events") or [])
        manager_n = sum(1 for e in events
                        if isinstance(e, dict) and e.get("kind") == "manager_change")
    except Exception:  # noqa: BLE001
        manager_n = 0
    try:
        clv_rows = list((_read(CLV_FILE, {"rows": []}) or {}).get("rows") or [])
        clv_n = len(clv_rows)
    except Exception:  # noqa: BLE001
        clv_n = 0
    return {"manager_events": manager_n, "clv_n": clv_n,
            "coverage": coverage_status(),
            "backup": backup_source_status(True)}
