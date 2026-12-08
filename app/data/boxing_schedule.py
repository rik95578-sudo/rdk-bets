"""Upcoming boxing bouts from Wikipedia, not from ESPN.

ESPN's public scoreboard rejects sport "boxing" with HTTP 400, so a card list
cannot come from the same endpoint as the UFC. English Wikipedia's MediaWiki
API already supplies fighter records. Bout pages in the year's "boxing matches"
category carry an infobox with the two fighters, their records and a date.
BoxRec is not used.
"""

from __future__ import annotations

import logging
import re
from datetime import date

from app.data.wiki import category_titles, wikitext

log = logging.getLogger("rdk.boxing")

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_DECIDED = re.compile(
    r"\b(win|won|wins|defeat|defeated|decision|draw|drew|knockout|no contest|technical knockout)\b|(?<![a-z])(?:ko|tko|ud|sd|md)(?![a-z])",
    re.I,
)
_INFOBOX_START = re.compile(r"\{\{\s*Infobox\s+boxing\s*match\b", re.I)
_PLACEHOLDER = re.compile(r"^(tba|tbd|unknown|n/?a|to be announced|to be determined)$", re.I)


def _strip_markup(value: str) -> str:
    value = re.sub(r"<ref\b[^>]*>.*?</ref>", " ", value, flags=re.I | re.S)
    value = re.sub(r"<ref\b[^>]*/>", " ", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\{\{[^{}]*\}\}", " ", value)
    return value.strip()


def _wiki_name(value: str) -> str:
    """Prefer the linked article title over a piped display name."""
    match = re.search(r"\[\[([^|\]#]+)(?:#[^|\]]*)?(?:\|[^\]]*)?\]\]", value)
    if match:
        return match.group(1).replace("_", " ").strip()
    return re.sub(r"\[\[|\]\]", "", _strip_markup(value)).strip()


def _plain(value: str) -> str:
    def _link(match: re.Match[str]) -> str:
        target = match.group(1).replace("_", " ").strip()
        display = (match.group(2) or "").strip()
        return display or target

    text = re.sub(r"\[\[([^|\]#]+)(?:#[^|\]]*)?(?:\|([^\]]*))?\]\]", _link, value)
    text = _strip_markup(text)
    return re.sub(r"\s+", " ", text).strip(" .")


def parse_fight_date(raw: str) -> date | None:
    text = _strip_markup(raw)
    start = re.search(r"\{\{\s*start date\s*\|\s*(\d{4})\s*\|\s*(\d{1,2})\s*\|\s*(\d{1,2})", raw, re.I)
    if start:
        try:
            return date(int(start.group(1)), int(start.group(2)), int(start.group(3)))
        except ValueError:
            return None
    iso = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    dmy = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text)
    if dmy and dmy.group(2).lower() in _MONTHS:
        try:
            return date(int(dmy.group(3)), _MONTHS[dmy.group(2).lower()], int(dmy.group(1)))
        except ValueError:
            return None
    mdy = re.search(r"([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", text)
    if mdy and mdy.group(1).lower() in _MONTHS:
        try:
            return date(int(mdy.group(3)), _MONTHS[mdy.group(1).lower()], int(mdy.group(2)))
        except ValueError:
            return None
    return None


def _infobox_fields(text: str) -> dict[str, str]:
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if _INFOBOX_START.search(line)), None)
    if start is None:
        return {}
    fields: dict[str, str] = {}
    for line in lines[start + 1:]:
        if line.strip() == "}}":
            break
        match = re.match(r"\s*\|\s*([^=]+?)\s*=\s*(.*)$", line)
        if match:
            fields[match.group(1).strip().lower()] = match.group(2).strip()
    return fields


def decided_result(result: str) -> bool:
    return bool(_DECIDED.search(_strip_markup(result)))


def bout_from_wikitext(text: str, *, today: date, page_title: str = "") -> dict | None:
    """A scheduled bout, or None when the page is a past result or has no date."""
    fields = _infobox_fields(text)
    if not fields:
        return None
    if decided_result(fields.get("result", "")):
        return None
    when = parse_fight_date(fields.get("fight date", ""))
    if when is None or when < today:
        return None
    fighter1 = _wiki_name(fields.get("fighter1", ""))
    fighter2 = _wiki_name(fields.get("fighter2", ""))
    if not fighter1 or not fighter2 or _PLACEHOLDER.match(fighter1) or _PLACEHOLDER.match(fighter2):
        return None
    location = _plain(fields.get("location", ""))
    return {
        "page": page_title,
        "date": when.isoformat(),
        "fighter1": fighter1,
        "fighter2": fighter2,
        "record1": _plain(fields.get("record1", "")),
        "record2": _plain(fields.get("record2", "")),
        "location": location,
    }


def upcoming_bouts(today: date | None = None) -> list[dict]:
    today = today or date.today()
    titles: list[str] = []
    for year in (today.year, today.year + 1):
        titles.extend(category_titles(f"Category:{year} boxing matches"))
    seen: set[str] = set()
    bouts: list[dict] = []
    for title in titles:
        if title in seen:
            continue
        seen.add(title)
        try:
            text = wikitext(title)
        except Exception as exc:
            log.info("boxing page %s skipped: %s", title, exc)
            continue
        bout = bout_from_wikitext(text, today=today, page_title=title)
        if bout:
            bouts.append(bout)
    bouts.sort(key=lambda bout: (bout["date"], bout["fighter1"]))
    log.info("boxing wikipedia cards: %s upcoming from %s pages", len(bouts), len(seen))
    return bouts
