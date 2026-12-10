"""Pytest wrapper for the DOM verification harness (tests/dom-harness/).

Runs node tests/dom-harness/harness.js, which loads the REAL shipped
app/static/js/app.js and app/static/js/pro.js into jsdom and drives them
with real DOM events. These tests assert the HARNESS itself works and
reports honestly; they deliberately do NOT assert every app check passes
— a FAIL inside the harness output is a finding about the app code for
the parent to fix, and must not turn the suite red. See
tests/dom-harness/README.md for the findings.
"""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / "tests" / "dom-harness" / "harness.js"
APP_JS = ROOT / "app" / "static" / "js" / "app.js"
PRO_JS = ROOT / "app" / "static" / "js" / "pro.js"

EXPECTED_IDS = {
    "3-competition",
    "1-summary",
    "2-back",
    "4-logbet",
    "5-delbet",
    "6-export",
    "7-alerts",
    "8-followups",
    "hypothesis",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def harness_output():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not available")
    proc = subprocess.run(
        [node, str(HARNESS)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"harness exited {proc.returncode}: {proc.stderr[-2000:]}"
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"harness did not print valid JSON: {exc}\nstdout tail: {proc.stdout[-2000:]}")


def test_harness_runs_and_reports_all_checks(harness_output):
    results = harness_output["results"]
    assert isinstance(results, list) and len(results) == len(EXPECTED_IDS)
    seen = set()
    for item in results:
        assert set(item) >= {"id", "title", "status", "evidence"}, f"malformed result: {item}"
        assert item["status"] in {"PASS", "FAIL", "CONFIRMED", "REFUTED", "INCONCLUSIVE"}, item
        assert item["evidence"], f"empty evidence for {item['id']}"
        seen.add(item["id"])
    assert seen == EXPECTED_IDS, f"missing checks: {EXPECTED_IDS - seen}"


def test_harness_tests_the_real_shipped_files(harness_output):
    """The harness must read the real files, not copies: its reported
    hashes must match the files on disk at run time."""
    files = harness_output["files"]
    assert files["app/static/js/app.js"]["sha256"] == _sha256(APP_JS)
    assert files["app/static/js/pro.js"]["sha256"] == _sha256(PRO_JS)


def test_hypothesis_verdict_is_recorded(harness_output):
    hyp = next(r for r in harness_output["results"] if r["id"] == "hypothesis")
    assert hyp["status"] in {"CONFIRMED", "REFUTED"}
    assert "app.js" in hyp["evidence"], "verdict must cite the exact code path"
