"""HTTP API and the installable web app. One process serves both."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.access import Gate, enforce, install_log_redaction, launch_start_url, resolve_access_hash
from app.config import settings
from app.errors import PredictError
from app import push
from app.chat import answer as chat_answer
from app.godmode import candidates, god_mode, log_picks, match_centre, odds_moves, settle, simulate, snapshot_odds, tracker, value_bets
from app.hub import Hub
from app.rdk_ai.runtime import RDK
from app.schema import FixtureOut, Health, Prediction, SportInfo
from app.web import render_index

log = logging.getLogger("rdk")
STATIC = Path(__file__).resolve().parent / "static"

SPLASHES = [
    (1170, 2532, 390, 844, 3),
    (1179, 2556, 393, 852, 3),
    (1290, 2796, 430, 932, 3),
    (1284, 2778, 428, 926, 3),
    (1242, 2688, 414, 896, 3),
    (828, 1792, 414, 896, 2),
    (1125, 2436, 375, 812, 3),
    (750, 1334, 375, 667, 2),
    (1206, 2622, 402, 874, 3),
    (1320, 2868, 440, 956, 3),
]


def create_app(
    load_data: bool | None = None,
    access_key: str | None = None,
    access_key_sha256: str | None = None,
    hash_file: str | None = None,
) -> FastAPI:
    if load_data is None:
        load_data = not settings.skip_data_load
    # Defaults of None mean "read the environment and deploy/access_key.sha256".
    # Pass access_key="" to force the app open, which the tests do.
    if access_key is None and access_key_sha256 is None and hash_file is None:
        expected_hash, source = resolve_access_hash()
    else:
        expected_hash, source = resolve_access_hash(access_key, access_key_sha256, hash_file)
    gate = Gate(expected_hash)
    install_log_redaction()
    if gate.enabled:
        log.info("owner access hash loaded from %s; the key is not logged", source or "configuration")
    else:
        log.info("no access hash configured; the app is open")
    hub = Hub()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.hub = hub
        if load_data:
            # Bind the port first. Platforms such as Render only route traffic once
            # the port is open, and a cold start can spend minutes downloading data.
            log.info("loading sports data in the background")
            import asyncio

            async def _warm() -> None:
                try:
                    await asyncio.to_thread(hub.load)
                except Exception:
                    log.exception("initial data load failed; retrying on the next refresh")
                await hub.refresh_loop()

            async def _watch() -> None:
                # Odds snapshots, pick settlement and alerts every 30 minutes.
                import time as _time

                last = 0.0
                while True:
                    await asyncio.sleep(30)
                    if not hub.loaded or _time.time() - last < 1800:
                        continue
                    last = _time.time()
                    try:
                        await asyncio.to_thread(_background_cycle, hub)
                    except Exception:
                        log.exception("background cycle failed")

            app.state.refresh = asyncio.create_task(_warm())
            app.state.watch = asyncio.create_task(_watch())
        else:
            hub.loaded = True
        yield
        for name in ("refresh", "watch"):
            task = getattr(app.state, name, None)
            if task:
                task.cancel()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        summary="Match probabilities for football and other sports. Not a bookmaker.",
        description=(
            f"{settings.app_name} estimates probabilities for match outcomes and likely scores. "
            "Figures are probabilities, not guarantees, and the service does not take bets or handle money. "
            "18+. Please gamble responsibly."
        ),
        lifespan=lifespan,
        root_path=settings.root_path,
    )
    app.state.hub = hub
    app.state.gate = gate

    @app.middleware("http")
    async def owner_gate(request: Request, call_next):
        response = await enforce(request, call_next, gate)
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home() -> str:
        return render_index(SPLASHES)

    @app.get("/offline.html", include_in_schema=False)
    def offline():
        return FileResponse(STATIC / "offline.html")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(STATIC / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/robots.txt", include_in_schema=False)
    def robots() -> PlainTextResponse:
        return PlainTextResponse("User-agent: *\nDisallow: /\n", media_type="text/plain")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest(request: Request):
        prefix = settings.public_prefix
        icons = [
            {"src": f"{prefix}/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": f"{prefix}/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": f"{prefix}/static/icons/icon-maskable-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
            {"src": f"{prefix}/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ]
        # A public fetch must not contain the key. Safari receives it only when
        # it requests the manifest with the owner's cookie, which is what Add
        # to Home Screen does. iOS then opens that start_url in the standalone
        # app, which does not share Safari's cookies, and the first launch
        # stores the key in the app's own cookie.
        accepted = gate.accepted_key(request) if gate.enabled else None
        if gate.enabled and accepted:
            start = launch_start_url(prefix, accepted)
            name, short, description = settings.app_name, settings.app_short_name, settings.app_description
        elif gate.enabled:
            start = f"{prefix}/" if prefix else "/"
            name, short, description = "Private", "Private", ""
        else:
            start = f"{prefix}/" if prefix else "/"
            name, short, description = settings.app_name, settings.app_short_name, settings.app_description
        return JSONResponse(
            media_type="application/manifest+json",
            headers={"Cache-Control": "private, no-store"},
            content={
                "id": prefix or "/",
                "name": name,
                "short_name": short,
                "description": description,
                "start_url": start,
                "scope": f"{prefix}/" if prefix else "/",
                "display": "standalone",
                "display_override": ["standalone", "browser"],
                "orientation": "portrait",
                "background_color": settings.background_color,
                "theme_color": settings.theme_color,
                "icons": icons,
            },
        )

    @app.get("/health", response_model=Health)
    @app.get("/api/health", response_model=Health)
    def health() -> dict:
        sports = []
        for sport in hub.snapshot().values():
            info = sport.describe()
            sports.append({"id": info["id"], "name": info["name"], "available": info["available"], "data_through": info.get("data_through")})
        return {
            "status": "ok",
            "app": settings.app_name,
            "data_loaded": hub.loaded,
            "loaded_at": hub.loaded_at,
            "sports": sports,
        }

    @app.get("/api/sports", response_model=list[SportInfo])
    def sports() -> list[dict]:
        return [sport.describe() for sport in hub.snapshot().values()]

    @app.get("/api/sports/{sport_id}", response_model=SportInfo)
    def sport_detail(sport_id: str) -> dict:
        sport = _sport(hub, sport_id)
        return sport.describe()

    @app.get("/api/sports/{sport_id}/competitions")
    def competitions(sport_id: str) -> list:
        return _sport(hub, sport_id).competitions()

    @app.get("/api/sports/{sport_id}/fixtures", response_model=list[FixtureOut])
    def fixtures(
        sport_id: str,
        competition: str | None = None,
        days: int = Query(14, ge=1, le=40),
    ) -> list[dict]:
        return _sport(hub, sport_id).fixtures_public(competition, days)

    @app.get("/api/suggest")
    def suggest(sport: str, q: str = "", competition: str | None = None, limit: int = Query(8, ge=1, le=20)) -> list[dict]:
        return _sport(hub, sport).suggest(q, competition, limit)

    @app.get("/api/predict", response_model=Prediction)
    def predict(
        sport: str,
        home: str | None = None,
        away: str | None = None,
        competition: str | None = None,
        fixture_id: str | None = None,
        surface: str | None = None,
        best_of: int | None = None,
    ) -> dict:
        return _predict(hub, sport, home=home, away=away, competition=competition, fixture_id=fixture_id, surface=surface, best_of=best_of)

    @app.get("/api/predict/{sport_id}/{fixture_id}", response_model=Prediction)
    def predict_fixture(sport_id: str, fixture_id: str) -> dict:
        return _predict(hub, sport_id, fixture_id=fixture_id)

    @app.get("/api/godmode")
    def godmode_route(threshold: float = Query(0.70, ge=0.5, le=0.95), days: int = Query(7, ge=1, le=14)) -> dict:
        _ready(hub)
        out = god_mode(hub, threshold, days)
        out["ai"] = {"total_matches": RDK.summary()["total_matches"], "live_sports": sorted(RDK.states)}
        return out

    @app.get("/api/value")
    def value_route(min_edge: float = Query(0.03, ge=0.0, le=1.0)) -> dict:
        _ready(hub)
        return value_bets(hub, min_edge)

    @app.get("/api/odds/moves")
    def odds_route() -> dict:
        return odds_moves()

    @app.get("/api/tracker")
    def tracker_route() -> dict:
        return tracker(hub)

    @app.get("/api/ai/summary")
    def ai_summary() -> dict:
        return RDK.summary()

    @app.get("/api/match/{sport_id}/centre")
    def match_centre_route(sport_id: str, home: str, away: str) -> dict:
        _ready(hub)
        return match_centre(hub, sport_id, home, away)

    @app.get("/api/simulate")
    def simulate_route(sport: str, fixture_id: str | None = None, home: str | None = None, away: str | None = None,
                       competition: str | None = None, sims: int = Query(10000, ge=1000, le=20000)) -> dict:
        pred = _predict(hub, sport, home=home, away=away, competition=competition, fixture_id=fixture_id)
        return {"home": pred["home"], "away": pred["away"], **simulate(pred, sims)}

    @app.post("/api/chat")
    async def chat_route(request: Request) -> dict:
        body = await request.json()
        message = str(body.get("message", ""))[:500]
        if not hub.loaded:
            return {"answer": "I'm still loading the sports data. Give me a minute and ask again.", "source": "rules", "data": {}}
        import asyncio

        return await asyncio.to_thread(chat_answer, hub, message, body.get("history") or [], body.get("context") or {},
                                       bool(body.get("llm", True)))

    @app.get("/api/push/key")
    def push_key() -> dict:
        return {"enabled": push.enabled(), "key": push.public_key()}

    @app.post("/api/push/subscribe")
    async def push_subscribe(request: Request) -> dict:
        try:
            count = push.subscribe(await request.json())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "subscribers": count}

    @app.post("/api/push/test")
    def push_test() -> dict:
        return {"sent": push.broadcast({"title": "RDK BETS", "body": "Alerts are on. High-confidence picks, not guarantees.", "fixture_id": None})}

    @app.get("/api/alerts")
    def alerts_route() -> dict:
        return {"alerts": push.recent_alerts(), "push_enabled": push.enabled()}

    @app.post("/api/refresh")
    def refresh() -> dict:
        if hub._refreshing:
            return {"status": "running"}
        import threading

        threading.Thread(target=hub.refresh, daemon=True).start()
        return {"status": "started"}

    return app


def _ready(hub: Hub) -> None:
    if not hub.loaded:
        raise HTTPException(status_code=503, detail="Warming up: loading free sports data. Try again in a minute.", headers={"Retry-After": "30"})


def _background_cycle(hub: Hub) -> None:
    snapshot_odds(hub)
    cands = candidates(hub, force=True)
    log_picks([c for c in cands if c["probability"] >= 0.70 and c["key"] != "draw"])
    settle(hub)
    push.check_alerts(cands)


def _sport(hub: Hub, sport_id: str):
    sport = hub.get(sport_id)
    if sport is None and not hub.loaded:
        raise HTTPException(status_code=503, detail="Warming up: loading free sports data. Try again in a minute.", headers={"Retry-After": "30"})
    if sport is None:
        known = ", ".join(hub.snapshot()) or "none loaded"
        raise HTTPException(status_code=404, detail=f"Unknown sport '{sport_id}'. Loaded: {known}.")
    return sport


def _predict(hub: Hub, sport_id: str, **kwargs) -> dict:
    sport = _sport(hub, sport_id)
    try:
        return sport.predict(**kwargs)
    except PredictError as exc:
        raise HTTPException(status_code=exc.status, detail={"message": exc.message, "candidates": exc.candidates}) from exc


def app() -> FastAPI:
    """Uvicorn factory."""
    return create_app()
