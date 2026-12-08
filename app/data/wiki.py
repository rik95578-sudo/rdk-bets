"""Wikipedia infobox records via the public MediaWiki API. No BoxRec scraping."""

from __future__ import annotations

import logging
from urllib.parse import urlencode

from app.models.records import FighterRecord, parse_infobox
from app.store import cache_path, cached_json

log = logging.getLogger("rdk.wiki")

API = "https://en.wikipedia.org/w/api.php"


def _get(params: dict) -> dict:
    query = urlencode(params)
    url = f"{API}?{query}"
    # Include the real query identity. A shared fallback key previously cached
    # every parse under one file.
    identity = "&".join(f"{key}={params[key]}" for key in sorted(params) if key != "format")
    safe = "".join(ch if ch.isalnum() else "_" for ch in identity)[:140]
    path = cache_path("wiki", f"{params.get('action', 'q')}_{safe}.json")
    payload = cached_json(url, path, max_age_hours=36, timeout=25)
    return payload if isinstance(payload, dict) else {}


def search_titles(query: str) -> list[str]:
    payload = _get(
        {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": "5",
            "format": "json",
        }
    )
    hits = ((payload.get("query") or {}).get("search")) or []
    return [hit.get("title") for hit in hits if hit.get("title")]


def category_titles(title: str, limit: int = 80) -> list[str]:
    """Article titles in a Wikipedia category. A missing category is an empty list."""
    titles: list[str] = []
    token = None
    while len(titles) < limit:
        params = {
            "action": "query",
            "list": "categorymembers",
            "cmtitle": title,
            "cmlimit": "50",
            "cmnamespace": "0",
            "format": "json",
        }
        if token:
            params["cmcontinue"] = token
        try:
            payload = _get(params)
        except Exception as exc:
            log.info("wikipedia category %s failed: %s", title, exc)
            break
        members = ((payload.get("query") or {}).get("categorymembers")) or []
        for member in members:
            name = member.get("title")
            if name:
                titles.append(name)
        token = (payload.get("continue") or {}).get("cmcontinue")
        if not token:
            break
    return titles[:limit]


def wikitext(title: str) -> str:
    payload = _get(
        {
            "action": "parse",
            "page": title,
            "prop": "wikitext",
            "format": "json",
            "redirects": "1",
        }
    )
    return ((payload.get("parse") or {}).get("wikitext") or {}).get("*") or ""


def _name_overlap(query: str, other: str) -> float:
    from app.naming import norm, score_keys

    return score_keys(norm(query), norm(other))


def fighter_record(name: str, *, sport: str) -> FighterRecord:
    hint = "boxer" if sport == "boxing" else "mixed martial artist"
    titles = search_titles(f"{name} {hint}") + search_titles(name)
    ranked = sorted({title for title in titles if title}, key=lambda title: _name_overlap(name, title), reverse=True)
    errors: list[str] = []
    for title in ranked:
        # Rivalries share pages. Require the title itself to name this fighter.
        if _name_overlap(name, title) < 0.72:
            continue
        try:
            text = wikitext(title)
        except Exception as exc:
            errors.append(str(exc))
            continue
        record = parse_infobox(text, fallback_name=name)
        if not record or record.bouts <= 0:
            continue
        if _name_overlap(name, record.name) < 0.6 and _name_overlap(name, title) < 0.9:
            continue
        record.page = title
        record.name = record.name or name
        return record
    detail = " Wikipedia did not return a usable professional record."
    if errors:
        detail = " The Wikipedia request failed, so this bout cannot be priced from a record."
    raise LookupError(f"No public record found for {name}.{detail}")
