"""Button audit batch B (pro.js only): bugs 3-6 + God Mode load-more.

Source-assertion tests: the fixes replace native dialogs (prompt/confirm/alert,
silently dismissed/blocked in the audit browser / iOS webview) with inline UI
plus a visible toast, so the tests assert the dialogs are gone and the inline
replacements are present. Plus a TestClient smoke test that pro.js still serves.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

PRO_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "pro.js"


@pytest.fixture(scope="module")
def src():
    return PRO_JS.read_text(encoding="utf-8")


def test_no_native_dialogs_anywhere(src):
    # prompt()/confirm()/alert() are dismissed/blocked silently in the audit
    # browser / iOS webview, so the action silently never happens.
    assert "prompt(" not in src
    assert "confirm(" not in src
    assert "alert(" not in src


def test_toast_helper_present(src):
    assert "function toast(" in src
    assert 'el.className = "toast"' in src
    assert 'el.setAttribute("role", "status")' in src
    assert "setTimeout(() => el.remove(), 4000)" in src
    assert 'document.body.appendChild(el)' in src


def test_bug3_log_bet_inline_form(src):
    # First click swaps the card's pick-actions for an inline stake form;
    # no prompt() for stake or odds.
    assert 'id="lb-stake"' in src
    assert 'id="lb-confirm"' in src
    assert 'id="lb-cancel"' in src
    assert "Bet logged ✓" in src
    assert "rdk_bets" in src
    assert "result: \"pending\"" in src or 'result: "pending"' in src
    assert "pick_id: d.id" in src


def test_bug4_delete_immediate_with_undo(src):
    # Click deletes immediately (no confirm) and offers Undo in the toast,
    # restoring that exact bet object.
    assert '"Bet deleted"' in src
    assert '"Undo"' in src
    assert "Bet restored" in src
    assert "list.splice(idx, 1)" in src
    assert 'data-delbet' in src


def test_bug5_push_subscribe_never_swallows_errors(src):
    # subscribePush wraps everything in try/catch returning false; the
    # #push-on handler has .then().catch() and always shows inline status.
    assert "catch { return false; }" in src
    assert 't.id === "push-on"' in src
    assert ".catch(() => { S.pushNote = pushFail;" in src
    assert "Alerts on ✓" in src
    assert "Alerts on — you'll get 75%+ picks and 10%+ edges" in src
    assert "S.pushNote" in src
    assert "Home Screen icon (iOS 16.4+)" in src


def test_bug6_export_gives_feedback_and_fallback(src):
    assert "Bankroll exported — check your downloads" in src
    assert "rdk-bets-bankroll-" in src
    assert "Download didn't start?" in src
    assert ">Tap here</a>" in src
    assert "bk-export-fallback" in src


def test_god_mode_load_more(src):
    assert "godLimit: 80" in src
    assert "picks.slice(0, S.godLimit)" in src
    assert "showing ${Math.min(picks.length, S.godLimit)} of ${picks.length}" in src
    assert 'id="gm-more"' in src
    assert "Load more (80)" in src
    assert "S.godLimit += 80" in src


def test_pro_js_serves_200():
    with TestClient(create_app(load_data=False, access_key="")) as client:
        r = client.get("/static/js/pro.js")
        assert r.status_code == 200
        assert "function toast(" in r.text
        assert "prompt(" not in r.text
