"""HTML shell. The name lives in config so the manifest, title and wordmark stay in step."""

from __future__ import annotations

from app.config import settings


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
<link rel="stylesheet" href="{prefix}/static/css/app.css">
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
  <button type="button" data-tab="about" class="tab">
    <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 11v5M12 8h.01" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
    About
  </button>
</nav>
<script src="{prefix}/static/js/app.js" defer></script>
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
