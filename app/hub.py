"""Loads every sport module and swaps in a fresh copy on refresh."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timezone

from app.config import settings
from app.sports.baseball import Baseball
from app.sports.combat import Boxing, MMA
from app.sports.cricket import Cricket
from app.sports.football import Football
from app.sports.ice_hockey import IceHockey
from app.sports.points_sports import AmericanFootball, Basketball
from app.sports.tennis import Tennis

log = logging.getLogger("rdk.hub")

FACTORIES = [
    Football,
    Basketball,
    AmericanFootball,
    IceHockey,
    Baseball,
    Tennis,
    Boxing,
    MMA,
    Cricket,
]


class Hub:
    def __init__(self) -> None:
        self.sports: dict[str, object] = {}
        self.loaded = False
        self.loaded_at: str | None = None
        self._lock = threading.Lock()
        self._refreshing = False

    def load(self) -> None:
        # Sports are independent: load them in parallel so a cold start
        # costs the slowest sport, not the sum of all nine. RDK AI is
        # built afterwards, once, from the finished snapshot.
        from concurrent.futures import ThreadPoolExecutor

        def _load_one(factory):
            sport = factory()
            log.info("loading %s", sport.id)
            sport.load()
            return sport

        sports: dict[str, object] = {}
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for sport in pool.map(_load_one, FACTORIES):
                    sports[sport.id] = sport
        except Exception:  # noqa: BLE001 - a failed parallel load falls back to sequential
            log.exception("parallel load failed; retrying sequentially")
            sports = {}
            for factory in FACTORIES:
                sport = factory()
                log.info("loading %s", sport.id)
                sport.load()
                sports[sport.id] = sport
        with self._lock:
            self.sports = sports
            self.loaded = True
            self.loaded_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        log.info("all sports loaded")
        try:
            from app.rdk_ai.runtime import RDK

            RDK.build(sports)
        except Exception:  # noqa: BLE001
            log.exception("RDK AI build failed; base models still serve")
            return
        # Cup and European games (fixture congestion) come from ESPN's free scoreboard;
        # fetched after the main load so they never delay the first predictions.
        from app.memtrim import trim

        trim()
        threading.Thread(target=self._espn_context, args=(sports,), daemon=True).start()

    @staticmethod
    def _espn_context(sports: dict) -> None:
        try:
            from app.espn_soccer import recent
            from app.rdk_ai.runtime import RDK

            rows = recent(days=32)
            RDK.set_espn(rows, sports)
            log.info("ESPN context added: %s matches", len(rows))
            del rows
            from app.memtrim import trim

            trim()
        except Exception:  # noqa: BLE001
            log.exception("ESPN context failed; factors use league data only")

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return dict(self.sports)

    def get(self, sport_id: str):
        sport = self.snapshot().get(sport_id)
        if sport is None:
            return None
        return sport

    async def refresh_loop(self) -> None:
        while True:
            await asyncio.sleep(max(1.0, settings.refresh_hours) * 3600)
            await asyncio.to_thread(self.refresh)

    def refresh(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        try:
            log.info("refresh started")
            self.load()
        finally:
            self._refreshing = False
