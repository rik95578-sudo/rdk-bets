"""Runtime configuration. Nothing here requires an API key."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    app_name: str = os.getenv("APP_NAME", "RDK BETS")
    app_short_name: str = os.getenv("APP_SHORT_NAME", "RDK BETS")
    app_description: str = os.getenv(
        "APP_DESCRIPTION",
        "Match probabilities for football, boxing, tennis, basketball and more.",
    )
    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = int(os.getenv("PORT", "7860"))
    # Public URL prefix when the app is mounted under a subpath. Empty at domain root.
    public_prefix: str = os.getenv("PUBLIC_PREFIX", os.getenv("ROOT_PATH", "")).rstrip("/")
    root_path: str = os.getenv("ROOT_PATH", "")
    cache_dir: Path = Path(os.getenv("DATA_CACHE", str(ROOT / "data" / "cache")))
    refresh_hours: float = float(os.getenv("REFRESH_HOURS", "12"))
    user_agent: str = os.getenv(
        "HTTP_USER_AGENT",
        "RDK-BETS/1.0 (match probabilities; educational; no API key)",
    )
    # Optional. The free models never read this. See README.
    odds_api_key: str = os.getenv("ODDS_API_KEY", "")
    # Optional, env-var only — never put a key value in code. Read by the
    # ZEUS / accuracy integrations (see app/integrations/).
    pitchapi_key: str = os.getenv("PITCHAPI_KEY", "")
    football_data_org_key: str = os.getenv("FOOTBALL_DATA_ORG_KEY", "")
    sportmonks_key: str = os.getenv("SPORTMONKS_KEY", "")
    api_football_key: str = os.getenv("API_FOOTBALL_KEY", "")
    skip_data_load: bool = _flag("SKIP_DATA_LOAD", False)
    theme_color: str = "#071422"
    background_color: str = "#06101c"
    accent: str = "#3DFF8F"

    # Prespecified blend: half the model, half a de-vigged book. Not fit on the holdout.
    market_weight: float = float(os.getenv("MARKET_WEIGHT", "0.5"))
    football_half_life_days: float = 140.0


settings = Settings()
