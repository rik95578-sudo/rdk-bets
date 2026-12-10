"""Tiny client for ESPN's public, key-free scoreboard JSON.

Responses are cached. This is not an official API and it is only used for
fixtures and recent final scores, alongside the bulk historical files.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from app.store import cache_path, cached_json

log = logging.getLogger("rdk.espn")


def scoreboard(sport: str, league: str, day: str | None = None, *, max_age_hours: float = 6) -> dict | None:
    url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"
    if day:
        url += f"?dates={day}"
    path = cache_path("espn", f"{sport}_{league}_{day or 'current'}.json")
    try:
        payload = cached_json(url, path, max_age_hours=max_age_hours, timeout=25)
    except Exception as exc:
        log.info("scoreboard %s/%s %s failed: %s", sport, league, day or "", exc)
        return None
    if not isinstance(payload, dict):
        return None
    # Competition check (10 Dec 2026, Benfica v OFI Crete): ESPN really does
    # return that pairing under uefa.europa, and UEFA's own Matchday 6 list
    # confirms it — a Portuguese club CAN meet a Greek club in the Europa
    # League league phase, so nationality is never a reason to drop a
    # fixture. What must never happen is a board for one competition being
    # labelled as another: until now nothing checked that the payload ESPN
    # returned was actually the league that was asked for, so a wrong-league
    # payload (stale/mis-keyed cache, ESPN-side mix-up) would have been
    # listed under the wrong competition with no warning. Drop it instead
    # and let the caller treat the league as unavailable, as it already
    # does for a failed fetch. Only enforced when the payload names a
    # league; payloads without league metadata keep working as before.
    leagues = payload.get("leagues") or []
    if leagues and isinstance(leagues[0], dict):
        returned = (leagues[0].get("slug") or "").strip()
        if returned and returned != league:
            log.warning(
                "scoreboard %s/%s returned league %s — dropping payload, not labelling it %s",
                sport, league, returned, league,
            )
            return None
    return payload


def calendar_days(payload: dict | None, start: date, end: date) -> list[str]:
    if not payload:
        return []
    leagues = payload.get("leagues") or []
    raw = []
    if leagues:
        raw = leagues[0].get("calendar") or []
    days = []
    for entry in raw:
        if not isinstance(entry, str):
            continue
        stamp = entry[:10]
        try:
            current = date.fromisoformat(stamp)
        except ValueError:
            continue
        if start <= current <= end:
            days.append(current.strftime("%Y%m%d"))
    return sorted(set(days))


def window_days(start: date, count: int) -> list[str]:
    return [(start + timedelta(days=offset)).strftime("%Y%m%d") for offset in range(count)]


def iter_competitions(payload: dict | None):
    if not payload:
        return
    for event in payload.get("events") or []:
        groupings = event.get("groupings") or []
        if groupings:
            for group in groupings:
                for comp in group.get("competitions") or []:
                    yield event, comp
            continue
        for comp in event.get("competitions") or []:
            yield event, comp


def side_name(side: dict) -> str | None:
    athlete = side.get("athlete") or {}
    team = side.get("team") or {}
    return athlete.get("displayName") or athlete.get("fullName") or team.get("displayName") or team.get("name")


def side_score(side: dict) -> float | None:
    score = side.get("score")
    if isinstance(score, dict):
        score = score.get("value")
    if score in (None, ""):
        return None
    try:
        return float(score)
    except (TypeError, ValueError):
        return None


def event_state(comp: dict, event: dict) -> str:
    status = comp.get("status") or event.get("status") or {}
    kind = status.get("type") or {}
    return kind.get("state") or ""
