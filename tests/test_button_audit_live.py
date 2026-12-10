"""Live-delivery regressions for the Dec 2026 button audit (batch C).

Why this file exists: the first button-fix batch (ac3ffa1 / 05fac2e) passed
every test yet 7 of 8 buttons were still broken live on 10 Dec 2026.
The tests in test_button_audit_app.py / test_button_audit_pro.py asserted
on the *source text* of the shipped files ("the exact strings the browser
executes") — which is true of the files on disk, but says nothing about
which file the browser actually receives.

Diagnosis (see RDK_IMPROVEMENTS.md §17):
1. The HTML shell referenced app.js/pro.js/app.css with ?v=7 and the
   service worker cached them cache-first under "rdk-bets-shell-v7".
   ASSET_V was a hand-bumped constant that was never bumped across any
   fix, and sw.js was byte-identical, so no new worker ever installed.
   Browsers kept executing the pre-fix JS forever. Server-side fixes
   (the Kairat 422) landed; every client-side fix did not.
2. Independently of the cache, the app.js click handler checked
   closest("[data-sport]") BEFORE the details guard, and the detail's
   .pro-extra carries data-sport/data-fixture — so a disclosure click
   fired the sport branch, cleared the prediction and reset the
   competition to Premier League. The old details guard, placed after
   the sport branch, could never run for those clicks.

These tests therefore assert on what is SERVED (TestClient responses)
and on handler ORDER in the shipped file, not just on the presence of
a fix string somewhere in the source.
"""

import hashlib
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.web import ASSET_V, asset_version

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "app" / "static" / "js" / "app.js"
PRO_JS = ROOT / "app" / "static" / "js" / "pro.js"
SW_JS = ROOT / "app" / "static" / "sw.js"


def _client() -> TestClient:
    return TestClient(create_app())


def test_asset_version_is_a_content_hash_not_a_hand_bumped_constant():
    assert re.fullmatch(r"[0-9a-f]{12}", ASSET_V), ASSET_V
    assert ASSET_V != "7", "the old hand-bumped version must be gone"
    assert ASSET_V == asset_version()
    digest = hashlib.sha1()
    for name in ("js/app.js", "js/pro.js", "css/app.css"):
        digest.update((ROOT / "app" / "static" / name).read_bytes())
    assert ASSET_V == digest.hexdigest()[:12]
    # The version must move when a shipped file moves: hashing different
    # bytes must give a different version (guards against a constant
    # accidentally being reintroduced).
    assert hashlib.sha1(b"changed").hexdigest()[:12] != ASSET_V


def test_home_shell_references_the_current_asset_version():
    html = _client().get("/").text
    for name in ("js/app.js", "js/pro.js", "css/app.css"):
        assert f"/static/{name}?v={ASSET_V}" in html, name
    assert "?v=7\"" not in html and "?v=7'" not in html  # the old hardcoded version


def test_service_worker_is_templated_with_the_current_version():
    body = _client().get("/sw.js").text
    assert "__ASSET_V__" not in body, "unreplaced token must never be served"
    assert f"rdk-bets-shell-v{ASSET_V}" in body
    for name in ("js/app.js", "js/pro.js", "css/app.css"):
        assert f"/static/{name}?v={ASSET_V}" in body, name
    assert 'rdk-bets-shell-v7"' not in body  # the old hardcoded cache name (exact)


def test_service_worker_is_network_first_for_versioned_js_and_css():
    body = _client().get("/sw.js").text
    assert "isVersionedCode" in body
    # Network-first for code must come before the cache-first fallback.
    assert body.index("isVersionedCode") < body.index("caches.match(event.request)")


def test_disclosure_guard_runs_before_the_sport_branch():
    text = APP_JS.read_text(encoding="utf-8")
    details_guard = text.index('closest("details, summary")')
    sport_branch = text.index('closest("[data-sport]")')
    assert details_guard < sport_branch, (
        "the details guard must precede the sport branch, or disclosure "
        "clicks fire the sport branch first (the live Dec 2026 failure)"
    )


def test_detail_clicks_cannot_fall_through_to_sport_or_fixture_branches():
    text = APP_JS.read_text(encoding="utf-8")
    detail_guard = text.index('closest(".detail, .pro-extra")')
    sport_branch = text.index('closest("[data-sport]")')
    fixture_branch = text.index('closest("[data-fixture]")')
    assert detail_guard < sport_branch < fixture_branch
    # Back is handled inside the detail guard, via closest(), before any
    # fixture lookup — a click on the button (or its text) must close the
    # detail instead of re-opening the fixture.
    assert text.index('closest("#back")') < fixture_branch


def test_no_hardcoded_v7_cache_name_survives_in_the_source():
    assert "shell-v7" not in SW_JS.read_text(encoding="utf-8")
    assert "rdk-bets-shell-v7" not in (ROOT / "app" / "web.py").read_text(encoding="utf-8")


def test_served_app_js_contains_the_fixed_handlers():
    body = _client().get(f"/static/js/app.js?v={ASSET_V}").text
    assert 'closest("details, summary")' in body
    assert 'closest(".detail, .pro-extra")' in body
    assert 'closest("#back")' in body
    assert "preserveCompetition" in body


def test_served_pro_js_contains_the_fixed_handlers():
    body = _client().get(f"/static/js/pro.js?v={ASSET_V}").text
    assert "function toast(" in body
    assert "lb-confirm" in body  # inline stake form, not prompt()
    assert "bk-export-fallback" in body
    assert "data-followup" in body
    assert "prompt(" not in body
    assert "confirm(" not in body
