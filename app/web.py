"""HTML shell. The name lives in config so the manifest, title and wordmark stay in step."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.config import settings

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_VERSIONED = ("js/app.js", "js/pro.js", "css/app.css")


def asset_version() -> str:
    """Content hash of the shipped static files.

    The version is derived from the file bytes, never hand-bumped: any
    change to app.js, pro.js or app.css produces a new ?v=… URL and a new
    service-worker cache name, so browsers and the service worker cannot
    keep serving the previous JS/CSS. (A hand-bumped constant was the
    reason the Dec 2026 button fixes never reached the live app: ASSET_V
    stayed "7" across every fix, and the cache-first service worker kept
    serving the v7 files forever while the server-side fixes landed.)
    """
    digest = hashlib.sha1()
    for name in _VERSIONED:
        digest.update(Path(_STATIC_DIR / name).read_bytes())
    return digest.hexdigest()[:12]


ASSET_V = asset_version()


def render_index(splashes: list[tuple[int, int, int, int, int]]) -> str:
    prefix = settings.public_prefix
    splash_links = []
    for width, height, device_w, device_h, ratio in splashes:
        href = f"{prefix}/static/splash/splash-{width}x{height}.png"
        media = (
            f"(device-width: {device_w}px) and (device-height: {device_h}px) "
            f"and (-webkit-device-pixel-ratio: {ratio}) and (orientation: portrait)"
        )
        splash_links.append(
            f'<link rel="apple-touch-startup-image" media="{media}" href="{href}">'
        )
    splash_html = "\n".join(splash_links)
    name = _esc(settings.app_name)
    short = _esc(settings.app_short_name)
    description = _esc(settings.app_description)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="{settings.theme_color}">
<meta name="description" content="{description}">
<meta name="app-base" content="{_esc(prefix)}">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="{short}">
<title>{name}</title>
<link rel="manifest" href="{prefix}/manifest.webmanifest">
<link rel="icon" href="{prefix}/static/icons/icon-32.png" sizes="32x32" type="image/png">
<link rel="apple-touch-icon" href="{prefix}/static/icons/apple-touch-icon.png">
{splash_html}
<link rel="stylesheet" href="{prefix}/static/css/app.css?v={ASSET_V}">
</head>
<body>
<div class="safe-top" aria-hidden="true"></div>
<header class="top">
  <div class="brand">
    <img src="{prefix}/static/icons/icon-192.png" width="40" height="40" alt="">
    <div>
      <p class="wordmark"><span class="rdk">RDK</span> <span class="bets">BETS</span></p>
      <p class="promise">Probabilities, not guarantees</p>
    </div>
  </div>
  <span class="upd" role="status" aria-live="polite"><i></i>updating…</span>
</header>
<div class="sports" id="sports" role="tablist" aria-label="Sports"></div>
<div class="comp-wrap" id="comp-wrap"></div>
<main id="main"></main>
<p class="age-note">18+ · Gamble responsibly · <a href="https://www.begambleaware.org/" rel="noopener noreferrer">begambleaware.org</a></p>
<nav class="tabbar" aria-label="Sections">
  <button type="button" data-tab="fixtures" class="tab is-on">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
    Fixtures
  </button>
  <button type="button" data-tab="predict" class="tab">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19V9M12 19V5M19 19v-7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
    Predict
  </button>
  <button type="button" data-tab="god" class="tab tab-god">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13 2 4 14h7l-1 8 9-12h-7l1-8z" fill="currentColor"/></svg>
    GOD MODE
  </button>
  <button type="button" data-tab="tools" class="tab">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h4M12 17h8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="16" cy="7" r="2" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="10" cy="17" r="2" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>
    Tools
  </button>
  <button type="button" data-tab="ai" class="tab">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h14v10H9l-4 4V5z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="M9 10h.01M12 10h.01M15 10h.01" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>
    RDK AI
  </button>
</nav>
<script src="{prefix}/static/js/pro.js?v={ASSET_V}" defer></script>
<script src="{prefix}/static/js/app.js?v={ASSET_V}" defer></script>
</body>
</html>
"""


def _esc(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
