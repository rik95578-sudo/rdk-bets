"""HTTP API and the installable web app. One process serves both."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.access import Gate, enforce, install_log_redaction, launch_start_url, resolve_access_hash
from app.config import settings
from app.errors import PredictError
from app import live, push, snapshot, storage
from app import accuracy, safe_acca, superbrain, zeus
from app.integrations import football_data_org, pitchapi, sportmonks
from app.godmode import load_cached as load_cached_candidates
from app.chat import answer as chat_answer
from app.godmode import football_factors, candidates, god_mode, log_picks, match_centre, odds_moves, settle, simulate, snapshot_odds, tracker, value_bets
from app.hub import Hub
from app.rdk_ai.runtime import RDK
from app.schema import FixtureOut, Health, Prediction, SportInfo
from app.web import render_index

log = logging.getLogger("rdk")
STATIC = Path(__file__).resolve().parent / "static"

# Shown in place of a stale snapshot's dead-sport error while the first load
# after a deploy is still running. The snapshot is restored from Postgres
# before hub.load() finishes, so without this the app shows the previous
# run's fatal error ("football-data.co.uk did not return enough results")
# as if it were today's answer — and "Try again" just re-serves the same
# stale snapshot. The rewrite is serve-time only; the stored snapshot is
# never changed.
STALE_SPORT_MESSAGE = (
    "Updating data — the first load after this deploy is still running. "
    "Fixtures will appear when it finishes."
)


def _neutralise_stale_sports(path: str, text: str) -> str:
    """Replace a stale snapshot's dead-sport error with the updating message.

    Only applies to sport describe responses (/api/sports, /api/sports/<id>)
    served while the hub is still loading. Returns the original text
    unchanged when it is not such a response or cannot be parsed.
    """
    if path != "/api/sports" and not (path.startswith("/api/sports/") and path.count("/") == 3):
        return text
    try:
        import json as _json

        body = _json.loads(text)
    except (ValueError, TypeError):
        return text
    rows = body if isinstance(body, list) else [body] if isinstance(body, dict) else None
    if rows is None:
        return text
    changed = False
    for row in rows:
        if isinstance(row, dict) and row.get("available") is False:
            row["error"] = STALE_SPORT_MESSAGE
            changed = True
    if not changed:
        return text
    try:
        import json as _json

        return _json.dumps(body, default=str)
    except (TypeError, ValueError):
        return text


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
                # Restore the last saved responses and God Mode list first (a second
                # or two), so the app shows data immediately while sports data loads.
                try:
                    await asyncio.to_thread(_restore)
                except Exception:
                    log.exception("snapshot restore failed")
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

            async def _tick() -> None:
                # Light jobs: live scores, saving the response snapshot, self keep-alive.
                import time as _time

                last_save = last_ping = _time.time()
                while True:
                    await asyncio.sleep(15)
                    try:
                        if live.due():
                            await asyncio.to_thread(live.poll)
                        if hub.loaded and _time.time() - last_save > 180:
                            last_save = _time.time()
                            await asyncio.to_thread(snapshot.save)
                        if _time.time() - last_ping > 240:
                            last_ping = _time.time()
                            await asyncio.to_thread(_self_ping)
                    except Exception:
                        log.exception("tick failed")

            app.state.refresh = asyncio.create_task(_warm())
            app.state.watch = asyncio.create_task(_watch())
            app.state.tick = asyncio.create_task(_tick())
        else:
            hub.loaded = True
        yield
        for name in ("refresh", "watch", "tick"):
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
    async def last_known(request: Request, call_next):
        # Registered before owner_gate, so it runs inside the gate (only for the owner).
        path = request.url.path
        if request.method != "GET" or not snapshot.cacheable(path):
            return await call_next(request)
        key = snapshot.key_for(path, request.url.query)
        if not hub.loaded:
            hit = snapshot.get(key)
            if hit is not None:
                # A stale describe must never show a previous run's fatal
                # error as today's answer (see _neutralise_stale_sports).
                body_text = _neutralise_stale_sports(path, hit[1])
                return Response(body_text, media_type="application/json",
                                headers={"X-RDK-Stale": "1", "X-RDK-Snapshot-At": str(int(hit[0])), "Cache-Control": "no-store"})
            return await call_next(request)
        response = await call_next(request)
        if response.status_code != 200 or "application/json" not in response.headers.get("content-type", ""):
            return response
        body = b"".join([chunk async for chunk in response.body_iterator])
        try:
            snapshot.put(key, body.decode())
        except Exception:  # noqa: BLE001
            pass
        headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        return Response(body, status_code=200, headers=headers, media_type="application/json")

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

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        # Tiny public endpoint for keep-alive pings.
        return {"ok": True, "loaded": hub.loaded}

    @app.get("/api/live")
    def live_route() -> dict:
        return live.view()

    @app.get("/api/status")
    def status_route() -> dict:
        from app import weather
        from app.integrations import api_football, odds_api

        football = hub.snapshot().get("football")
        football_status = None
        if football is not None:
            football_status = {
                "available": bool(getattr(football, "available", False)),
                "degraded": bool(getattr(football, "degraded", False)),
                "history_source": getattr(football, "history_source", "unknown"),
                "matches": len(getattr(football, "matches", []) or []),
                "leagues_fitted": len(getattr(football, "models", {}) or {}),
                "fixtures": len(getattr(football, "fixtures", []) or []),
                "data_through": getattr(football, "data_through", None),
                "error": getattr(football, "error", None),
            }
        return {"data_loaded": hub.loaded, "loaded_at": hub.loaded_at, "refreshing": hub._refreshing,
                "storage": storage.status(), "snapshot": {"responses": snapshot.count()},
                "live": live.status(), "odds_api": odds_api.status(), "api_football": api_football.status(),
                "pitchapi": pitchapi.status(), "football_data_org": football_data_org.status(),
                "sportmonks": sportmonks.status(), "football": football_status,
                "weather": weather.status() if callable(weather.status) else weather.status}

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
            "serving_snapshot": (not hub.loaded) and snapshot.count() > 0,
            "loaded_at": hub.loaded_at,
            "sports": sports,
        }

    @app.get("/api/sports", response_model=list[SportInfo])
    def sports() -> list[dict]:
        rows = [sport.describe() for sport in hub.snapshot().values()]
        if not rows and not hub.loaded:
            _ready(hub)
        return rows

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

    @app.get("/api/zeus")
    def zeus_route(fixture_id: str | None = None, sport: str = "football",
                   home: str | None = None, away: str | None = None,
                   competition: str | None = None) -> dict:
        """ZEUS: ALPHA & OMEGA goal-precision forecast for one football fixture."""
        if sport != "football":
            raise HTTPException(status_code=400, detail="ZEUS forecasts football fixtures only")
        _ready(hub)
        try:
            if fixture_id:
                pred = _predict(hub, "football", fixture_id=fixture_id)
            else:
                pred = _predict(hub, "football", home=home, away=away, competition=competition)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=404, detail=f"Fixture not found: {exc}") from exc
        expected = pred.get("expected") or {}
        lam_h = float(expected.get("home") or 1.4)
        lam_a = float(expected.get("away") or 1.1)
        rho = -0.1
        try:
            sport_obj = hub.get("football")
            model = (getattr(sport_obj, "models", {}) or {}).get(pred.get("competition_id") or "")
            if model is not None:
                rho = float(model.rho)
        except Exception:  # noqa: BLE001
            pass
        from app.integrations import api_football as _af

        telemetry = {
            "lineups_known": False, "xg_known": False, "xg_source": None,
            "sportmonks": sportmonks.status().get("note") or "key set — NOT verified feeding data",
            "api_football": str(_af.status()),
            "odds_api": "NOT CONNECTED — no key in this app" if not settings.odds_api_key
                         else "connected — read live from app.integrations.odds_api.status()",
        }
        return zeus.zeus_forecast(
            pred.get("home") or home or "", pred.get("away") or away or "",
            pred.get("competition_name") or pred.get("competition_id") or "",
            pred.get("start_time"), lam_h, lam_a, rho,
            book=None, lineup_known=False, xg_known=False, xg_source=None,
            telemetry=telemetry)

    @app.get("/api/accuracy")
    def accuracy_route() -> dict:
        return accuracy.accuracy_summary()

    @app.get("/api/accuracy/lessons")
    def lessons_route() -> dict:
        return accuracy.lessons_summary()

    @app.post("/api/accuracy/lock")
    async def lock_route(request: Request) -> dict:
        body = await request.json()
        try:
            return accuracy.lock_prediction(
                body.get("fixture_id"), body.get("sport", "football"),
                body.get("league", ""), body.get("home"), body.get("away"),
                body.get("kickoff"), body.get("predicted_score"),
                body.get("pick"), body.get("confidence", 50),
                body.get("probs"), body.get("markets"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/accuracy/grade")
    def grade_route() -> dict:
        graded = accuracy.grade_finished(hub)
        return {"graded": graded, **accuracy.accuracy_summary()}

    @app.get("/api/acca/safe")
    def safe_acca_route() -> dict:
        return safe_acca.safe_acca(candidates(hub, wait=False))

    @app.get("/api/football-data/backtest")
    def football_data_backtest_route() -> dict:
        return football_data_org.backtest()

    @app.get("/api/superbrain")
    def superbrain_route() -> dict:
        return superbrain.diagnostics()

    @app.get("/api/godmode")
    def godmode_route(threshold: float = Query(0.70, ge=0.5, le=0.95), days: int = Query(7, ge=1, le=14)) -> dict:
        out = god_mode(hub, threshold, days)
        out["building"] = bool(out.get("building")) or not hub.loaded
        out["ai"] = {"total_matches": RDK.summary()["total_matches"], "live_sports": sorted(RDK.states)}
        return out

    @app.get("/api/value")
    def value_route(min_edge: float = Query(0.03, ge=0.0, le=1.0)) -> dict:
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

    @app.get("/api/match/football/factors")
    def factors_route(fixture_id: str) -> dict:
        _ready(hub)
        return football_factors(hub, fixture_id)

    def _report() -> dict:
        return (RDK.summary().get("sports", {}).get("football", {}) or {}).get("report", {}) or {}

    @app.get("/api/scanners")
    def scanners_route(threshold: float = Query(0.70, ge=0.5, le=0.95)) -> dict:
        from app import extras

        return extras.scanners(candidates(hub, wait=False), threshold, _report())

    @app.get("/api/markets/prediction")
    def prediction_markets_route() -> dict:
        from app import extras

        return extras.compare_prediction_markets(candidates(hub, wait=False))

    @app.get("/api/markets/sharp")
    def sharp_route() -> dict:
        from app import extras
        from app.integrations import odds_api

        return {"arbitrage": odds_api.arbitrage(), "middles": odds_api.middles(), "lines": extras.line_moves(),
                "odds_api": odds_api.status(),
                "sharp_vs_soft": [c for c in candidates(hub, wait=False) if c.get("sharp_prob") is not None][:60]}

    @app.get("/api/sportsdata/{name}")
    def sportsdata_route(name: str) -> dict:
        from app import extras

        fns = {"nba": extras.nba_four_factors, "nhl": extras.nhl_possession, "f1": extras.f1,
               "mlb": lambda: extras.mlb_starters(hub)}
        if name not in fns:
            raise HTTPException(status_code=404, detail="Unknown data set")
        out = fns[name]()
        return out if isinstance(out, dict) else {"rows": out}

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
        raise HTTPException(status_code=503, detail="Updating data. This refreshes by itself.", headers={"Retry-After": "30"})


def _restore() -> None:
    storage.init()
    snapshot.load()
    n = load_cached_candidates()
    log.info("restored %s God Mode candidates; storage %s", n, storage.status()["backend"])


def _self_ping() -> None:
    """Keep the free instance awake between outside pings (Render sleeps after 15 idle minutes).

    Uses the public URL so the request counts as inbound traffic. A 401 would be fine too;
    /healthz is public."""
    import os

    import httpx

    base = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not base:
        return
    try:
        httpx.get(f"{base}/healthz", timeout=10)
    except Exception as exc:  # noqa: BLE001
        log.info("self ping failed: %s", type(exc).__name__)


def _prewarm_snapshot(hub: Hub) -> None:
    """Save every sport's fixture list (as the app requests it) so the next cold start
    can show any tab instantly, not just the ones someone opened."""
    sports = hub.snapshot()
    snapshot.put("/api/sports", [s.describe() for s in sports.values()])
    for sid, sport in sports.items():
        try:
            info = sport.describe()
            snapshot.put(f"/api/sports/{sid}", info)
            comps = [c.get("id") for c in (info.get("competitions") or []) if c.get("id")] or [None]
            for comp in comps:
                rows = sport.fixtures_public(comp, 16)
                key = snapshot.key_for(f"/api/sports/{sid}/fixtures", f"competition={comp}&days=16" if comp else "days=16")
                snapshot.put(key, rows)
        except Exception as exc:  # noqa: BLE001
            log.info("prewarm %s failed: %s", sid, exc)


def _background_cycle(hub: Hub) -> None:
    try:
        _prewarm_snapshot(hub)
    except Exception:  # noqa: BLE001
        log.exception("snapshot prewarm failed")
    try:
        from app.integrations import api_football, odds_api

        odds_api.refresh()
        api_football.check_plan()
    except Exception:  # noqa: BLE001
        log.exception("integrations refresh failed")
    snapshot_odds(hub)
    cands = candidates(hub, force=True)
    log_picks([c for c in cands if c["probability"] >= 0.70 and c["key"] != "draw"])
    settle(hub)
    try:
        accuracy.grade_finished(hub)
    except Exception:  # noqa: BLE001 - grading must never break the cycle
        log.exception("accuracy grading failed")
    push.check_alerts(cands)
    snapshot.save()


def _sport(hub: Hub, sport_id: str):
    sport = hub.get(sport_id)
    if sport is None and not hub.loaded:
        raise HTTPException(status_code=503, detail="Updating data. This refreshes by itself.", headers={"Retry-After": "30"})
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
