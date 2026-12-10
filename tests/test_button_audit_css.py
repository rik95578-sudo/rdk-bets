"""Regression tests for the button-audit CSS fix (clipped chips).

"Winner" in GOD MODE was clipped to "Win..." and the Tools "About" tab
to "A": both rows render as ``<div class="sports gm-markets">`` /
``<div class="sports tool-chips">`` (see app/static/js/pro.js), so they
inherited .sports' ``display: flex`` + ``overflow-x: auto`` with a hidden
scrollbar. The fix makes only those two selectors wrap onto multiple
lines; the main top sport-tabs row (.sports) must stay scrollable.

These are source assertions on app/static/css/app.css only -- no app
code, JS, colours or palette are involved.
"""

import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "app.css"


def _read_css():
    return CSS_PATH.read_text(encoding="utf-8")


def _rule_block(css, selector_pattern):
    """Return the declaration block of the first rule matching selector_pattern."""
    match = re.search(selector_pattern + r"\s*\{([^}]*)\}", css, re.S)
    assert match, f"rule not found in app.css: {selector_pattern}"
    return match.group(1)


def test_gm_markets_and_tool_chips_wrap():
    css = _read_css()
    block = _rule_block(css, r"\.gm-markets,\s*\.tool-chips")
    assert "flex-wrap: wrap" in block
    assert "overflow-x: visible" in block
    assert "display: flex" in block


def test_gm_markets_and_tool_chips_override_comes_after_sports():
    """Same specificity as .sports, so the wrap rule must come later to win."""
    css = _read_css()
    sports_pos = re.search(r"\.sports\s*\{", css).start()
    override_pos = re.search(r"\.gm-markets,\s*\.tool-chips\s*\{", css).start()
    assert override_pos > sports_pos


def test_main_sports_row_still_scrolls():
    css = _read_css()
    block = _rule_block(css, r"\.sports")
    assert "display: flex" in block
    assert "overflow-x: auto" in block
    assert "flex-wrap" not in block
    assert "overflow-x: visible" not in block


def test_wrap_rule_adds_no_colours():
    """Fix must use no new colours / palette change."""
    css = _read_css()
    block = _rule_block(css, r"\.gm-markets,\s*\.tool-chips")
    assert "#" not in block
    assert "color" not in block
    assert "background" not in block
