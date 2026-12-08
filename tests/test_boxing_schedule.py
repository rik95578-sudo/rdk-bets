"""Upcoming boxing cards are parsed from Wikipedia infoboxes. IPL uses the current zip name."""

from datetime import date

from app.data.boxing_schedule import bout_from_wikitext
from app.sports.cricket import _ZIPS

FURY = """
{{Infobox Boxingmatch
|fight date    = December 11, 2026
|location      = [[Principality Stadium]], [[Cardiff]], Wales
|fighter1      = [[Tyson Fury]]
|record1       = 36–2–1 (25 KO)
|fighter2      = [[Anthony Joshua]]
|record2       = 30–4 (27 KO)
|result        =
}}
"""

PAST = """
{{Infobox boxing match
| fight date   = 16 July 2026
| fighter1     = [[Ryan Garcia]]
| record1      = 24–1 (20 KO)
| fighter2     = [[Conor Benn]]
| record2      = 23–1 (14 KO)
| result       = Garcia wins by 2nd-round '''[[Technical Knockout|TKO]]'''
}}
"""

START_DATE = """
{{Infobox boxing match
| fight date   = {{Start date|2026|12|20|df=y}}
| location     = [[Madison Square Garden]]
| fighter1     = [[Naoya Inoue|Inoue]]
| record1      = 31-0 (27 KO)
| fighter2     = [[Junto Nakatani]]
| record2      = 31-0 (24 KO)
| result       =
}}
"""


def test_future_infobox_is_a_card_and_a_decided_bout_is_not():
    today = date(2026, 12, 8)
    fury = bout_from_wikitext(FURY, today=today, page_title="Tyson Fury vs. Anthony Joshua")
    assert fury is not None
    assert fury["date"] == "2026-12-11"
    assert fury["fighter1"] == "Tyson Fury"
    assert fury["fighter2"] == "Anthony Joshua"
    assert fury["record1"].startswith("36")
    assert "Cardiff" in fury["location"]
    assert bout_from_wikitext(PAST, today=today, page_title="Ryan Garcia vs. Conor Benn") is None


def test_start_date_template_and_article_title_are_kept():
    bout = bout_from_wikitext(START_DATE, today=date(2026, 12, 8), page_title="Naoya Inoue vs. Junto Nakatani")
    assert bout is not None
    assert bout["date"] == "2026-12-20"
    assert bout["fighter1"] == "Naoya Inoue"
    assert bout["fighter2"] == "Junto Nakatani"


def test_a_bout_with_no_opponent_yet_is_not_listed():
    text = FURY.replace("[[Anthony Joshua]]", "TBA")
    assert bout_from_wikitext(text, today=date(2026, 12, 8), page_title="Tyson Fury vs. TBA") is None


def test_a_bout_before_today_is_not_upcoming():
    assert bout_from_wikitext(FURY, today=date(2026, 12, 12), page_title="Tyson Fury vs. Anthony Joshua") is None


def test_ipl_download_uses_the_canonical_zip_first():
    filename, *urls = _ZIPS["ipl"]
    assert filename == "ipl_json.zip"
    assert urls[0] == "https://cricsheet.org/downloads/ipl_json.zip"
    assert "https://cricsheet.org/downloads/ipl_male_json.zip" in urls
    assert urls.index("https://cricsheet.org/downloads/ipl_json.zip") < urls.index(
        "https://cricsheet.org/downloads/ipl_male_json.zip"
    )
