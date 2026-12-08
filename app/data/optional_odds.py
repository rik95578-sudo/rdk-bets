"""Optional The Odds API hook. Inactive unless ODDS_API_KEY is set, and never required."""

from __future__ import annotations

import logging

import httpx

from app.config import settings
from app.models.metrics import devig

log = logging.getLogger("rdk.odds")


def optional_match_odds(sport_key: str, home: str, away: str) -> tuple[float, float, float] | None:
    """Return decimal home/draw/away odds for one match, or None.

    Failures are swallowed. The free models do not depend on this.
    """
    if not settings.odds_api_key:
        return None
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds"
    try:
        response = httpx.get(
            url,
            params={
                "apiKey": settings.odds_api_key,
                "regions": "uk",
                "markets": "h2h",
                "oddsFormat": "decimal",
            },
            timeout=12,
            headers={"User-Agent": settings.user_agent},
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.info("optional odds skipped: %s", exc)
        return None
    home_l, away_l = home.lower(), away.lower()
    for event in payload if isinstance(payload, list) else []:
        names = {(event.get("home_team") or "").lower(), (event.get("away_team") or "").lower()}
        if home_l not in names and away_l not in names:
            continue
        books = event.get("bookmakers") or []
        if not books:
            continue
        market = next((m for m in books[0].get("markets") or [] if m.get("key") == "h2h"), None)
        if not market:
            continue
        prices = {o.get("name", "").lower(): o.get("price") for o in market.get("outcomes") or []}
        try:
            oh, od, oa = float(prices[home_l]), float(prices["draw"]), float(prices[away_l])
        except (KeyError, TypeError, ValueError):
            continue
        if min(oh, od, oa) <= 1:
            continue
        # Touch devig so a bad triple is rejected here rather than later.
        devig([oh, od, oa])
        return oh, od, oa
    return None
