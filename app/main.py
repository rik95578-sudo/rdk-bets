"""HTTP API and the installable web app. One process serves both."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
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
from app import (boxing_brain, check100, ensemble, gamedna, history_cache,
                 live_reprice, oracle, selfheal, superteacher, whatif)
from app import context_learn, fastupdate, signals as autolearn_signals
from app.integrations import football_data_org, pitchapi, sportmonks
from app.godmode import load_cached as load_cached_candidates
from app.chat import answer as chat_answer
from app.godmode import football_factors, candidates, god_mode, log_picks, match_centre, odds_moves, settle, simulate, snapshot_odds, tracker, value_bets
from app.hub import Hub
from app.rdk_ai.runtime import RDK
from app.schema import FixtureOut, Health, Prediction, SportInfo
from app.web import ASSET_V, render_index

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
                    import time as _wt

                    _warm_started = _wt.time()
                    await asyncio.to_thread(hub.load)
                    try:
                        _snap = hub.snapshot()
                        fastupdate.record_warmup(
                            datetime.fromtimestamp(_warm_started, timezone.utc).isoformat(timespec="seconds"),
                            datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            sports_loaded=len(_snap),
                            fixtures=sum(len(getattr(s, "fixtures", []) or []) for s in _snap.values()),
                            history_rows=sum(len(getattr(s, "matches", []) or []) for s in _snap.values()),
                        )
                        fastupdate.record_event("health", None, {"kind": "warmup", "loaded": hub.loaded})
                    except Exception:  # noqa: BLE001
                        log.exception("warmup record failed")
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
                last_selfheal = 0.0
                while True:
                    await asyncio.sleep(15)
                    try:
                        if live.due():
                            await asyncio.to_thread(live.poll)
                        # Self-heal health check every minute (tick runs
                        # every 15s; 60s cadence, never crashes the tick).
                        if _time.time() - last_selfheal > 60:
                            last_selfheal = _time.time()
                            try:
                                from app import selfheal as _sh

                                sports = {sid: sport.describe() for sid, sport in hub.snapshot().items()}
                                await asyncio.to_thread(_sh.health_check, sports, hub.loaded)
                            except Exception:  # noqa: BLE001
                                log.exception("self-heal tick check failed")
                        if hub.loaded and _time.time() - last_save > 180:
                            last_save = _time.time()
                            await asyncio.to_thread(snapshot.save)
                        # Self-ping every 60s (SELF_PING_CADENCE_SECONDS):
                        # while the app runs it calls its own /healthz so
                        # the instance stays warm between outside pings.
                        # _self_ping never raises and records its result
                        # in the self-heal log, so a failed ping can never
                        # crash this tick.
                        if _time.time() - last_ping > selfheal.SELF_PING_CADENCE_SECONDS:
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
        # The worker is templated, not served raw: its cache name and SHELL
        # URLs carry the same content-hash version as the HTML shell, so a
        # new static build installs a new worker and drops the old cache.
        # The __ASSET_V__ token must never appear in a live response.
        body = (STATIC / "sw.js").read_text(encoding="utf-8").replace("__ASSET_V__", ASSET_V)
        return Response(content=body, media_type="application/javascript", headers={"Cache-Control": "no-cache"})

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
                "weather": weather.status() if callable(weather.status) else weather.status,
                "helix": {"mode": "HELIX", "superteacher_runs": superteacher.status().get("runs"),
                          "ensemble_models": len(ensemble.MODEL_NAMES),
                          "history_cache": history_cache.status(),
                          "boxing_brain_graded": boxing_brain.summary().get("graded")},
                "ensemble_paused": [p["model"] for p in superteacher.status().get("paused") or []],
                "selfheal": selfheal.status(),
                "autolearn": {"fastupdate": fastupdate.status(), "signals": autolearn_signals.status(),
                              "context": context_learn.status()}}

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
        try:
            superteacher.teach_from_accuracy()
        except Exception:  # noqa: BLE001
            pass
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

    # ---------------------------------------------------------- HELIX mode
    @app.get("/api/superteacher")
    def superteacher_route() -> dict:
        return superteacher.status()

    @app.post("/api/superteacher/grade")
    async def superteacher_grade_route(request: Request) -> dict:
        body = await request.json()
        return superteacher.teach_from_model_results(body.get("model_results") or {})

    @app.post("/api/superteacher/teach")
    def superteacher_teach_route() -> dict:
        return superteacher.teach_from_accuracy()

    # --- Self-heal: auto bug-fix + auto-update + emergency manual controls.
    # Automatic by default; the emergency buttons below are the manual
    # override. Every route is behind the existing owner access-hash gate
    # (owner_gate middleware). Nothing here auto-deploys, deletes data,
    # changes a locked prediction, changes an env var or spends money.
    @app.get("/api/selfheal/health")
    def selfheal_health_route() -> dict:
        sports = {sid: sport.describe() for sid, sport in hub.snapshot().items()}
        return selfheal.health_summary(hub.loaded, sports)

    @app.post("/api/selfheal/check")
    def selfheal_check_route() -> dict:
        sports = {sid: sport.describe() for sid, sport in hub.snapshot().items()}
        return selfheal.health_check(sports, hub.loaded)

    @app.post("/api/selfheal/update-check")
    async def selfheal_update_check_route(request: Request) -> dict:
        body = await request.json()
        return selfheal.update_check(
            body.get("current_sha") or "", body.get("latest_sha") or "",
            body.get("changed_files") or [],
            int(body.get("test_count") or 0), int(body.get("tests_passed") or 0),
            int(body.get("tests_failed") or 0))

    @app.get("/api/emergency")
    def emergency_page_route() -> dict:
        return selfheal.emergency_page()

    @app.get("/api/emergency/status")
    def emergency_status_route() -> dict:
        return selfheal.emergency_status()

    @app.post("/api/emergency/pause")
    def emergency_pause_route() -> dict:
        return selfheal.pause()

    @app.post("/api/emergency/resume")
    def emergency_resume_route() -> dict:
        return selfheal.resume()

    @app.post("/api/emergency/rollback")
    def emergency_rollback_route() -> dict:
        saved = storage.read(snapshot.NAME, {})
        return selfheal.rollback(saved if isinstance(saved, dict) else {})

    @app.post("/api/emergency/redeploy")
    def emergency_redeploy_route() -> dict:
        return selfheal.redeploy()

    @app.get("/api/updates")
    def updates_route(since: int = Query(0, ge=0)) -> dict:
        """Incremental updates only: events since a sequence number.

        The frontend polls this instead of reloading whole sports — one
        score, one odds move, one lineup change at a time. Never a full
        reload, and the competition filter is never reset by it.
        """
        ev = fastupdate.events_since(since)
        return {**ev, "summary": fastupdate.summarise_delta(ev.get("events") or []),
                "loaded": hub.loaded}

    @app.get("/api/keepalive")
    def keepalive_route() -> dict:
        _events = fastupdate.events_since(0).get("events") or []
        _last = _events[-1].get("ts") if _events else None
        return fastupdate.keepalive_status(_last)

    @app.get("/api/autolearn")
    def autolearn_route() -> dict:
        return {"fastupdate": fastupdate.status(), "signals": autolearn_signals.status(),
                "context": context_learn.status(), "clv": context_learn.clv_summary(),
                "warmup": fastupdate.warmup_status(),
                "note": "Signals with known=False are data the free feeds do not carry — "
                        "they are listed, never invented, and never move a prediction."}

    @app.get("/api/autolearn/signals")
    def autolearn_signals_route() -> dict:
        return autolearn_signals.status()

    @app.get("/api/autolearn/clv")
    def autolearn_clv_route() -> dict:
        return context_learn.clv_summary()

    @app.post("/api/autolearn/clv")
    async def autolearn_clv_post_route(request: Request) -> dict:
        body = await request.json()
        return context_learn.record_clv(body.get("fixture_id"), body.get("market"),
                                        body.get("selection"), body.get("model_price"),
                                        body.get("closing_price"))

    @app.post("/api/autolearn/context-event")
    async def autolearn_context_event_route(request: Request) -> dict:
        body = await request.json()
        return context_learn.record_event(body.get("kind"), body.get("team"),
                                          body.get("detail"), body.get("date"))

    @app.post("/api/live/event")
    async def live_event_route(request: Request) -> dict:
        """Record a live event (goal / red card / injury) as reported.

        Goals are re-priced by GET /api/live/reprice. Red cards and
        injuries are NOT carried by the ESPN scoreboard feed, so they are
        recorded here and labelled as such — no re-price is invented for
        them, and the event is never claimed as feed-verified.
        """
        body = await request.json()
        kind = str(body.get("kind") or "").strip().lower()
        if kind not in ("goal", "red_card", "injury"):
            raise HTTPException(status_code=400, detail="kind must be goal, red_card or injury")
        ev = fastupdate.record_event(kind, body.get("fixture_id"),
                                     {"home": body.get("home"), "away": body.get("away"),
                                      "detail": body.get("detail"), "source": body.get("source") or "reported"})
        if kind == "goal":
            return {**ev, "repriced": False,
                    "note": "Goal recorded. Re-price it with GET /api/live/reprice."}
        return {**ev, "repriced": False,
                "note": f"{kind.replace('_', ' ').title()} is not carried by the ESPN scoreboard feed — "
                        "recorded as reported, no re-price applied, never invented."}

    @app.get("/api/ensemble")
    def ensemble_route(fixture_id: str, sport: str = "football") -> dict:
        _ready(hub)
        pred = _predict(hub, sport, fixture_id=fixture_id)
        outcomes = {o["key"]: float(o["probability"]) for o in pred.get("outcomes", [])}
        base = (outcomes.get("home", 1 / 3), outcomes.get("draw", 1 / 3), outcomes.get("away", 1 / 3))
        weights = superteacher.status().get("weights") or ensemble.PRIOR_WEIGHTS
        signals = {"dixon_coles": base, "rdk_ai": base, "elo": base}
        # Sharp money, where the feed carries it, is a real separate signal.
        sharp = None
        for cand in candidates(hub, wait=False) or []:
            if cand.get("fixture_id") == fixture_id and cand.get("sharp_prob") is not None:
                sharp = float(cand["sharp_prob"])
                break
        if sharp is not None:
            signals["sharp_money"] = (sharp, base[1], max(0.0, 1.0 - sharp - base[1]))
        return {"fixture_id": fixture_id, "home": pred.get("home"), "away": pred.get("away"),
                **ensemble.ensemble_vote(signals, weights),
                "autolearn_signals": autolearn_signals.status(),
                "note": "Only models with real numbers vote. Dixon-Coles, RDK AI "
                        "and Elo share the base prediction here until their "
                        "per-model graded records diverge — labelled, not hidden. "
                        "autolearn_signals lists which feeds exist; per-fixture "
                        "values are known only when the feed carries them for that "
                        "game, and unknown signals never move the vote."}

    @app.get("/api/match/{sport_id}/{fixture_id}/analysis")
    def match_analysis_route(sport_id: str, fixture_id: str) -> dict:
        _ready(hub)
        pred = _predict(hub, sport_id, fixture_id=fixture_id)
        outcomes = {o["key"]: float(o["probability"]) for o in pred.get("outcomes", [])}
        top_prob = max(outcomes.values()) if outcomes else None
        expected = pred.get("expected") or {}
        ctx: dict = {"lambda_home": expected.get("home"), "lambda_away": expected.get("away"),
                     "top_score_prob": (pred.get("most_likely_scores") or [{}])[0].get("probability"),
                     "matrix_priced": True}
        if sport_id == "football":
            sport_obj = hub.get("football")
            try:
                comp = pred.get("competition_id")
                ctx["home_form"] = {"results": _form_letters(sport_obj, comp, pred.get("home"))}
                ctx["away_form"] = {"results": _form_letters(sport_obj, comp, pred.get("away"))}
                ctx["h2h_n"] = len([m for m in getattr(sport_obj, "matches", [])
                                    if m["competition"] == comp and {m["home"], m["away"]} == {pred.get("home"), pred.get("away")}])
            except Exception:  # noqa: BLE001
                pass
        return {**check100.analyse100(pred.get("home") or "", pred.get("away") or "",
                                   pred.get("competition_name") or sport_id, ctx, top_prob=top_prob),
                "autolearn": {"signals": autolearn_signals.status(),
                              "context": context_learn.status(),
                              "note": "Section D (injuries/lineups) and F (weather/pitch/referee) "
                                      "checks are missing where the free feeds do not carry them — "
                                      "they cap the verdict at WATCH, never guessed."}}

    @app.get("/api/live/reprice")
    def live_reprice_route() -> dict:
        _ready(hub)
        events = live.view().get("events") or []
        out = []
        for ev in events:
            if ev.get("state") != "in" or ev.get("sport") in ("boxing", "mma"):
                continue
            try:
                pred = _predict(hub, ev.get("sport"), home=ev.get("home"), away=ev.get("away"))
            except Exception:  # noqa: BLE001
                continue
            try:
                sh, sa = int(ev.get("score_home") or 0), int(ev.get("score_away") or 0)
            except (TypeError, ValueError):
                continue
            before = {o["key"]: o["probability"] for o in pred.get("outcomes", [])}
            after = live_reprice.reprice(pred, sh, sa, ev.get("clock"), ev.get("sport"))
            live_reprice.log_reprice({"type": "live", "home": ev.get("home"), "away": ev.get("away"),
                                      "score": after["score"], "clock": ev.get("clock")}, before, after)
            out.append({"home": ev.get("home"), "away": ev.get("away"), "score": after["score"],
                        "clock": ev.get("clock"), "before": before, "after": after})
        return {"re-priced": out, "recent": live_reprice.recent(),
                "note": "Re-pricing is a labelled estimate from the live score and time left. Red cards and injuries are not in this feed — report one with POST /api/live/event and it is recorded as reported, never invented."}

    @app.get("/api/boxing/brain")
    def boxing_brain_route() -> dict:
        return boxing_brain.summary()

    @app.post("/api/boxing/brain/grade")
    async def boxing_brain_grade_route(request: Request) -> dict:
        body = await request.json()
        return boxing_brain.grade_fight(body.get("fighter_a"), body.get("fighter_b"),
                                        body.get("predicted_winner"), body.get("actual_winner"),
                                        body.get("predicted_method"), body.get("actual_method"))

    @app.get("/api/whatif")
    def whatif_route(fixture_id: str, change: str = "", team: str = "home") -> dict:
        _ready(hub)
        pred = _predict(hub, "football", fixture_id=fixture_id)
        expected = pred.get("expected") or {}
        changes = [{"change": c.strip(), "team": team} for c in change.split(",") if c.strip()]
        return whatif.what_if(float(expected.get("home") or 1.4), float(expected.get("away") or 1.1),
                              -0.1, changes)

    @app.post("/api/whatif")
    async def whatif_post_route(request: Request) -> dict:
        body = await request.json()
        return whatif.what_if(float(body.get("lambda_home") or 1.4), float(body.get("lambda_away") or 1.1),
                              float(body.get("rho") or -0.1), body.get("changes") or [])

    @app.get("/api/gamedna/{fixture_id}")
    def gamedna_route(fixture_id: str) -> dict:
        return gamedna.timeline(fixture_id)

    @app.post("/api/gamedna/{fixture_id}/snapshot")
    async def gamedna_snapshot_route(fixture_id: str, request: Request) -> dict:
        body = await request.json()
        return gamedna.record_snapshot(fixture_id, body.get("home") or "", body.get("away") or "",
                                       body.get("kind") or "lock", body.get("probs") or {},
                                       body.get("reason") or "", body.get("signals"))

    @app.get("/api/oracle")
    def oracle_route(fixture_id: str, sport: str = "football") -> dict:
        _ready(hub)
        pred = _predict(hub, sport, fixture_id=fixture_id)
        outcomes = {o["key"]: float(o["probability"]) for o in pred.get("outcomes", [])}
        top_prob = max(outcomes.values()) if outcomes else 0.5
        summary = accuracy.accuracy_summary()
        league_row = next((r for r in summary.get("by_league") or []
                           if r["league"] == (pred.get("competition_name") or pred.get("competition_id"))), None)
        weights = superteacher.status().get("weights") or {}
        known = sum(1 for v in (pred.get("expected") or {}).values() if v is not None)
        return {"fixture_id": fixture_id, "home": pred.get("home"), "away": pred.get("away"),
                **oracle.oracle_score(top_prob,
                                      league_result_pct=(league_row or {}).get("result_pct"),
                                      graded_n=(league_row or {}).get("n", 0),
                                      ensemble_spread=0.2, signals_known=known + 3,
                                      signals_total=20, edge=None)}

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
            return {"answer": "I'm still loading the sports data. Give me a minute and ask again.", "source": "rules", "data": {}, "followups": []}
        import asyncio

        context = body.get("context") or {}
        # The game the user is looking at: resolve it server-side from the
        # loaded board so follow-ups ("why?", "what about BTTS?") know which
        # game is meant, and the chat never has to trust client numbers.
        # _predict returns the full prediction (outcomes, markets, scores),
        # which is what the chat's describe/BTTS/goals lines read.
        if context.get("fixture_id") and not context.get("prediction"):
            try:
                context = dict(context)
                context["prediction"] = _predict(
                    hub, str(context.get("sport") or "football"),
                    fixture_id=str(context["fixture_id"]))
            except Exception:  # noqa: BLE001
                pass
        return await asyncio.to_thread(chat_answer, hub, message, body.get("history") or [], context,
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

    # ------------------------------------------------ §11/§12 wiring
    # Goal accuracy, God Mode 2, AI + AI Analysis, Engines, Analysis,
    # Personal and AppNav. All modules are pure backend data functions;
    # no colours, themes or UI styling are touched anywhere here.
    from app import ai_assistant, analysis, appnav, engines, goal_accuracy, godmode2, money, personal

    async def _body(request: Request) -> dict:
        try:
            body = await request.json()
            return body if isinstance(body, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _all_fixtures() -> list[dict]:
        rows: list[dict] = []
        for sport in hub.snapshot().values():
            try:
                rows.extend(sport.fixtures_public(None, 16))
            except Exception:  # noqa: BLE001
                continue
        return rows

    def _find_fixture(fixture_id: str) -> dict | None:
        for row in _all_fixtures():
            if str(row.get("id") or row.get("fixture_id")) == str(fixture_id):
                return row
        return None

    def _game_from_prediction(sport_id: str, fixture_id: str) -> dict:
        pred = _predict(hub, sport_id, fixture_id=fixture_id)
        outcomes = {o["key"]: float(o["probability"]) for o in pred.get("outcomes", [])}
        top = (pred.get("most_likely_scores") or [{}])[0]
        pick = max(outcomes, key=outcomes.get) if outcomes else None
        return {"home": pred.get("home"), "away": pred.get("away"),
                "league": pred.get("competition_name") or pred.get("competition_id"),
                "pick": pick, "confidence": round(100 * outcomes.get(pick, 0.5), 1) if pick else None,
                "predicted_score": f"{top.get('home')}-{top.get('away')}" if top.get("home") is not None else None,
                "expected": pred.get("expected") or {}, "outcomes": outcomes,
                "lambda_home": (pred.get("expected") or {}).get("home"),
                "lambda_away": (pred.get("expected") or {}).get("away")}

    # --- goal accuracy (§11)
    @app.get("/api/goal-accuracy/backtest")
    def goal_accuracy_backtest_route() -> dict:
        path = Path(__file__).resolve().parent.parent / "data" / "backtest_goals.json"
        if not path.exists():
            return {"available": False,
                    "note": "Goal-accuracy back-test has not been run in this build."}
        import json as _json

        return _json.loads(path.read_text())

    @app.post("/api/goal-accuracy/reprice")
    async def goal_accuracy_reprice_route(request: Request) -> dict:
        body = await _body(request)
        lam_h = float(body.get("lambda_home") or 1.4)
        lam_a = float(body.get("lambda_away") or 1.1)
        rho = float(body.get("rho") or -0.1)
        adjusted = goal_accuracy.apply_player_adjustments(lam_h, lam_a, body.get("absences") or [])
        lam_h, lam_a = adjusted["lambda_home"], adjusted["lambda_away"]
        out = goal_accuracy.reprice_on_lineup(
            lam_h, lam_a, rho, body.get("home_xi"), body.get("away_xi"),
            body.get("stars"), home_team=body.get("home"), away_team=body.get("away"))
        lam_h, lam_a = out.get("lambda_home", lam_h), out.get("lambda_away", lam_a)
        weather = goal_accuracy.weather_adjust(lam_h, lam_a, body.get("rain_mm"), body.get("wind_kmh"))
        lam_h, lam_a = weather["lambda_home"], weather["lambda_away"]
        if body.get("league"):
            lam_h, lam_a = goal_accuracy.corrected_lambdas(lam_h, lam_a, body["league"])
        return {"lambda_home": round(lam_h, 2), "lambda_away": round(lam_a, 2),
                "player_adjustments": adjusted["applied"], "weather": weather,
                "lineup": out, "note": "xG blend applies only when real xG is known for both teams."}

    # --- God Mode 2 (§12 A)
    @app.get("/api/godmode2")
    def godmode2_route(markets: str | None = None, min_prob: float = Query(0.70, ge=0.5, le=0.95),
                       leagues: str | None = None, max_legs: int | None = None,
                       sport: str | None = None) -> dict:
        rules: dict = {"min_prob": min_prob}
        if markets:
            rules["markets"] = [m.strip() for m in markets.split(",") if m.strip()]
        if leagues:
            rules["leagues"] = [m.strip() for m in leagues.split(",") if m.strip()]
        if max_legs is not None:
            rules["max_legs"] = max_legs
        if sport:
            rules["sport"] = sport
        return godmode2.build_godmode(candidates(hub, wait=False), rules)

    @app.get("/api/godmode2/x")
    def godmode2_x_route() -> dict:
        return godmode2.godmode_x(candidates(hub, wait=False))

    @app.get("/api/godmode2/levels")
    def godmode2_levels_route() -> dict:
        picks = godmode2.score_candidates(candidates(hub, wait=False))
        return {"picks": picks, "level_10_rule": godmode2.LEVEL_10_RULE,
                "criteria": godmode2.LEVEL_CRITERIA}

    @app.get("/api/godmode2/history")
    def godmode2_history_route() -> dict:
        return godmode2.godmode_history()

    @app.get("/api/godmode2/streaks")
    def godmode2_streaks_route() -> dict:
        return godmode2.godmode_streaks(godmode2._history())

    @app.get("/api/godmode2/sport/{sport}")
    def godmode2_sport_route(sport: str) -> dict:
        return godmode2.godmode_for_sport(sport, candidates(hub, wait=False))

    @app.post("/api/godmode2/live-rescan")
    async def godmode2_live_rescan_route(request: Request) -> dict:
        body = await _body(request)
        return godmode2.live_rescan(body.get("events") or [], candidates(hub, wait=False))

    @app.post("/api/godmode2/sharp")
    async def godmode2_sharp_route(request: Request) -> dict:
        body = await _body(request)
        return godmode2.sharp_move(body.get("book_odds"), body.get("pinnacle_prob"),
                                   body.get("soft_prob"), body.get("moved_at"),
                                   body.get("previous_pinnacle_prob"), body.get("previous_at"))

    @app.post("/api/godmode2/grade")
    async def godmode2_grade_route(request: Request) -> dict:
        body = await _body(request)
        return godmode2.grade_godmode_pick(body.get("pick") or {}, body.get("actual_score"))

    @app.post("/api/godmode2/time-machine")
    async def godmode2_time_machine_route(request: Request) -> dict:
        body = await _body(request)
        return godmode2.time_machine(body.get("date"), body.get("matches") or [])

    @app.post("/api/godmode2/best-odds")
    async def godmode2_best_odds_route(request: Request) -> dict:
        body = await _body(request)
        return godmode2.best_odds(body.get("prices") or {})

    @app.post("/api/godmode2/alerts")
    async def godmode2_alerts_route(request: Request) -> dict:
        body = await _body(request)
        return godmode2.silent_alerts(body.get("picks") or [])

    # --- Money layer (§18): God Mode / Predict value, Kelly, X, acca,
    # best bet, in-play value, paper profit. Paper only — no real bets,
    # no bet-site connection. API data only; no frontend JS is rewritten
    # here, so no UI element is claimed to exist until it renders.
    @app.get("/api/money")
    def money_summary_route() -> dict:
        return money.money_summary(candidates(hub, wait=False))

    @app.get("/api/money/value")
    def money_value_route(min_edge: float = Query(0.10, ge=0.0, le=1.0)) -> dict:
        return money.value_picks(candidates(hub, wait=False), min_edge=min_edge)

    @app.get("/api/money/clv")
    def money_clv_route() -> dict:
        return money.clv_report()

    @app.post("/api/money/clv")
    async def money_clv_post_route(request: Request) -> dict:
        body = await _body(request)
        return money.record_closing(body.get("fixture_id"), body.get("market"),
                                    body.get("selection"), body.get("model_price"),
                                    body.get("closing_price"), league=body.get("league"))

    @app.get("/api/money/x")
    def money_x_route() -> dict:
        return money.godmode_x_money(candidates(hub, wait=False))

    @app.get("/api/money/acca/safe")
    def money_acca_safe_route() -> dict:
        return money.safe_acca_from_candidates(candidates(hub, wait=False))

    @app.post("/api/money/acca")
    async def money_acca_route(request: Request) -> dict:
        body = await _body(request)
        return money.build_acca(body.get("picks") or [])

    @app.get("/api/predict/{sport_id}/{fixture_id}/best-bet")
    def best_bet_route(sport_id: str, fixture_id: str) -> dict:
        pred = _predict(hub, sport_id, fixture_id=fixture_id)
        # Real book prices for this fixture, from the God Mode candidates
        # for the same fixture — never invented.
        book: dict = {}
        for cand in candidates(hub, wait=False):
            if str(cand.get("fixture_id")) != str(fixture_id):
                continue
            price = cand.get("best_odds") or cand.get("book_odds")
            if not price:
                continue
            key = str(cand.get("key") or "")
            label = str(cand.get("selection") or "")
            book.setdefault(key, price)
            book.setdefault(label, price)
            book.setdefault(f"{cand.get('market')}:{label}", price)
        return money.best_bet(pred, book=book)

    @app.post("/api/money/inplay")
    async def money_inplay_route(request: Request) -> dict:
        body = await _body(request)
        picks = body.get("picks") or candidates(hub, wait=False)
        return money.inplay_value(body.get("event") or {}, picks)

    @app.get("/api/money/paper")
    def money_paper_route() -> dict:
        return money.paper_profit()

    @app.post("/api/money/paper/record")
    async def money_paper_record_route(request: Request) -> dict:
        body = await _body(request)
        return money.record_paper_pick(body.get("fixture_id"), body.get("selection"),
                                       body.get("prob"), body.get("odds"),
                                       market=body.get("market"))

    @app.post("/api/money/paper/settle")
    async def money_paper_settle_route(request: Request) -> dict:
        body = await _body(request)
        return money.settle_paper_pick(body.get("fixture_id"), bool(body.get("won")),
                                       selection=body.get("selection"))

    # --- AI + AI Analysis (§12 B/C)
    @app.post("/api/ai/voice-answer")
    async def ai_voice_answer_route(request: Request) -> dict:
        return ai_assistant.voice_answer(str((await _body(request)).get("text") or ""))

    @app.post("/api/ai/voice-input")
    async def ai_voice_input_route(request: Request) -> dict:
        return ai_assistant.voice_input(str((await _body(request)).get("transcript") or ""))

    @app.post("/api/ai/debate")
    async def ai_debate_route(request: Request) -> dict:
        return ai_assistant.debate_pick((await _body(request)).get("pick") or {})

    @app.post("/api/ai/research")
    async def ai_research_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.research_game(body.get("game") or {}, body.get("news_items"))

    @app.post("/api/ai/coach")
    async def ai_coach_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.coach_advice(body.get("user_picks"), body.get("user_style"))

    @app.post("/api/ai/live-commentary")
    async def ai_live_commentary_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.live_commentary(body.get("event") or {}, body.get("game_state"))

    @app.post("/api/ai/ask")
    async def ai_ask_route(request: Request) -> dict:
        return ai_assistant.ask_anything(str((await _body(request)).get("question") or ""))

    @app.post("/api/ai/feedback")
    async def ai_feedback_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.record_feedback(body.get("fixture_id"), body.get("pick"), body.get("thumb"))

    @app.get("/api/ai/feedback/summary")
    def ai_feedback_summary_route() -> dict:
        return ai_assistant.user_feedback_summary()

    @app.post("/api/ai/persona")
    async def ai_persona_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.persona_answer(body.get("persona") or "veteran", body.get("pick") or {})

    @app.post("/api/ai/match-preview")
    async def ai_match_preview_route(request: Request) -> dict:
        return ai_assistant.match_preview((await _body(request)).get("game") or {})

    @app.post("/api/ai/bias")
    async def ai_bias_route(request: Request) -> dict:
        return ai_assistant.spot_bias((await _body(request)).get("user_picks"))

    @app.post("/api/ai/simulate")
    async def ai_simulate_route(request: Request) -> dict:
        return ai_assistant.simulate_game((await _body(request)).get("game") or {})

    @app.post("/api/ai/memory")
    async def ai_memory_post_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.remember_user_fact(body.get("kind") or "note", body.get("value") or "")

    @app.get("/api/ai/memory")
    def ai_memory_route() -> dict:
        return ai_assistant.recall_user_context()

    @app.post("/api/ai/game-chat")
    async def ai_game_chat_route(request: Request) -> dict:
        body = await _body(request)
        game_data = body.get("game_data")
        if not game_data and body.get("fixture_id"):
            # Resolve the game's real numbers server-side from the loaded
            # board, so the caller never has to supply them (and can never
            # invent them). Unknown fixture → honest "no data", not a guess.
            try:
                row = _find_fixture(str(body.get("fixture_id")))
                if row is not None:
                    sport_id = str(row.get("sport") or row.get("sport_id") or "football")
                    game_data = _game_from_prediction(sport_id, str(body.get("fixture_id")))
            except Exception:  # noqa: BLE001
                game_data = None
        return ai_assistant.game_chat(body.get("fixture_id"), body.get("question") or "",
                                      game_data)

    @app.post("/api/ai/upset-finder")
    async def ai_upset_finder_route(request: Request) -> dict:
        return ai_assistant.upset_finder((await _body(request)).get("fixtures"))

    @app.post("/api/ai/player-analysis")
    async def ai_player_analysis_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.player_analysis(body.get("player") or "", body.get("stats"))

    @app.post("/api/ai/league-analysis")
    async def ai_league_analysis_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.league_analysis(body.get("league") or "", body.get("games"))

    @app.get("/api/ai/lessons")
    def ai_lessons_route() -> dict:
        return ai_assistant.ai_lessons()

    @app.post("/api/ai/acca-explainer")
    async def ai_acca_explainer_route(request: Request) -> dict:
        body = await _body(request)
        return ai_assistant.acca_explainer(body.get("legs"), body.get("candidates"))

    # --- Engines (§12 D)
    @app.get("/api/engines")
    def engines_route() -> dict:
        return engines.engines_status()

    @app.post("/api/engines/run")
    async def engines_run_route(request: Request) -> dict:
        return engines.run_all_engines((await _body(request)).get("game_data"))

    @app.post("/api/engines/teach")
    async def engines_teach_route(request: Request) -> dict:
        return engines.teach_engines((await _body(request)).get("engine_results"))

    # --- Analysis (§12 E)
    @app.post("/api/analysis/deep")
    async def analysis_deep_route(request: Request) -> dict:
        return analysis.deep_analysis((await _body(request)).get("game") or {})

    @app.post("/api/analysis/charts")
    async def analysis_charts_route(request: Request) -> dict:
        return analysis.charts((await _body(request)).get("game_or_league") or {})

    @app.post("/api/analysis/h2h")
    async def analysis_h2h_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.head_to_head(body.get("team_a") or "", body.get("team_b") or "",
                                    body.get("matches") or [])

    @app.post("/api/analysis/player-to-watch")
    async def analysis_player_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.player_to_watch(body.get("game") or {}, body.get("players") or [])

    @app.post("/api/analysis/streaks")
    async def analysis_streaks_route(request: Request) -> dict:
        return analysis.streaks((await _body(request)).get("matches") or [])

    @app.post("/api/analysis/what-moved")
    async def analysis_what_moved_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.what_moved(body.get("game") or {}, body.get("baseline_lambdas"),
                                  body.get("current_lambdas"), body.get("factors"))

    @app.post("/api/analysis/compare")
    async def analysis_compare_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.compare_teams(body.get("team_a") or "", body.get("team_b") or "",
                                     body.get("history") or [])

    @app.post("/api/analysis/league")
    async def analysis_league_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.league_profile(body.get("league") or "", body.get("matches") or [])

    @app.post("/api/analysis/team")
    async def analysis_team_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.team_profile(body.get("team") or "", body.get("matches") or [],
                                    body.get("positions"))

    @app.post("/api/analysis/manager")
    async def analysis_manager_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.manager_profile(body.get("manager") or "", body.get("matches") or [])

    @app.post("/api/analysis/referee")
    async def analysis_referee_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.referee_profile(body.get("referee") or "", body.get("matches") or [])

    @app.post("/api/analysis/stadium")
    async def analysis_stadium_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.stadium_profile(body.get("stadium") or "", body.get("matches") or [])

    @app.post("/api/analysis/season")
    async def analysis_season_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.season_probabilities(body.get("league_table") or [],
                                            body.get("remaining") or [],
                                            int(body.get("simulations") or 10000))

    @app.get("/api/analysis/lab/theories")
    def analysis_lab_theories_route() -> list[dict]:
        return analysis.list_theories()

    @app.post("/api/analysis/lab")
    async def analysis_lab_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.test_theory(body.get("theory") or "", body.get("matches") or [])

    @app.post("/api/analysis/market-trends")
    async def analysis_market_trends_route(request: Request) -> dict:
        body = await _body(request)
        return analysis.market_trends(body.get("graded_locks") or [], int(body.get("days") or 30))

    # --- Personal (§12 F)
    @app.post("/api/news/scan")
    async def news_scan_route(request: Request) -> dict:
        return personal.scan_news((await _body(request)).get("items"))

    @app.get("/api/brief")
    def brief_route() -> dict:
        return personal.daily_brief(_all_fixtures(), safe_acca.safe_acca(candidates(hub, wait=False)),
                                    accuracy.lessons_summary())

    @app.get("/api/paper-bankroll")
    def paper_bankroll_route() -> dict:
        return personal.PaperBankroll.load().status()

    @app.post("/api/paper-bankroll/bet")
    async def paper_bankroll_bet_route(request: Request) -> dict:
        body = await _body(request)
        book = personal.PaperBankroll.load()
        out = book.record_bet(body.get("fixture_id"), body.get("selection"),
                              body.get("prob"), body.get("odds"),
                              body.get("stake"), body.get("market"))
        book.save()
        return out

    @app.post("/api/paper-bankroll/settle")
    async def paper_bankroll_settle_route(request: Request) -> dict:
        body = await _body(request)
        book = personal.PaperBankroll.load()
        out = book.settle_bet(body.get("fixture_id"), bool(body.get("won")), body.get("selection"))
        book.save()
        return out

    @app.post("/api/follow")
    async def follow_route(request: Request) -> dict:
        return {"followed": personal.follow_team((await _body(request)).get("team") or "")}

    @app.get("/api/followed")
    def followed_route() -> dict:
        return {"followed": personal.followed_teams()}

    @app.post("/api/smart-alerts")
    async def smart_alerts_route(request: Request) -> dict:
        body = await _body(request)
        return {"alerts": personal.smart_alerts(body.get("followed") or personal.followed_teams(),
                                                body.get("events") or [])}

    @app.get("/api/match/{sport_id}/{fixture_id}/why")
    def why_route(sport_id: str, fixture_id: str) -> dict:
        _ready(hub)
        return personal.why_page(_game_from_prediction(sport_id, fixture_id))

    @app.post("/api/head-to-head")
    async def head_to_head_route(request: Request) -> dict:
        body = await _body(request)
        return personal.head_to_head_league(body.get("rdk"), body.get("book"), body.get("ours"))

    @app.get("/api/ghosts")
    def ghosts_route() -> list[dict]:
        return personal.ghost_bettors()

    @app.get("/api/ghosts/bankrolls")
    def ghosts_bankrolls_route() -> list[dict]:
        return personal.ghost_bankrolls()

    @app.post("/api/ghosts/pick")
    async def ghosts_pick_route(request: Request) -> dict:
        body = await _body(request)
        return personal.ghost_pick(body.get("persona") or "", body.get("candidates") or [])

    @app.post("/api/lineup/predict")
    async def lineup_predict_route(request: Request) -> dict:
        body = await _body(request)
        return personal.predicted_lineup(body.get("team") or "", body.get("history") or [])

    @app.post("/api/lineup/check")
    async def lineup_check_route(request: Request) -> dict:
        body = await _body(request)
        return personal.self_check(body.get("predicted_xi") or [], body.get("real_xi") or [],
                                  body.get("team"), body.get("fixture_id"))

    @app.post("/api/frontpage")
    async def frontpage_route(request: Request) -> dict:
        body = await _body(request)
        return personal.personal_frontpage(body.get("profile") or {}, body.get("fixtures"))

    # --- AppNav (§12 G, incl. section buttons)
    @app.get("/api/nav")
    def nav_route() -> dict:
        return appnav.nav_data(_all_fixtures(), (live.view().get("events") or []),
                               safe_acca.safe_acca(candidates(hub, wait=False)), brief_ready=True)

    @app.get("/api/today")
    def today_route() -> dict:
        return appnav.today_games(_all_fixtures())

    @app.get("/api/games-by-day")
    def games_by_day_route(day: str) -> dict:
        return appnav.games_by_day(_all_fixtures(), day)

    @app.get("/api/search/teams")
    def search_teams_route(q: str = "") -> list:
        names = sorted({f.get("home") for f in _all_fixtures()} | {f.get("away") for f in _all_fixtures()} - {None})
        return appnav.search_teams(q, [{"name": n} for n in names if n])

    @app.get("/api/search/fighters")
    def search_fighters_route(q: str = "") -> list:
        return appnav.search_fighters(q, [])

    @app.get("/api/filters")
    def filters_get_route() -> dict:
        return appnav.load_filters()

    @app.post("/api/filters")
    async def filters_post_route(request: Request) -> dict:
        return appnav.save_filters(await _body(request))

    @app.get("/api/refresh-status")
    def refresh_status_route() -> dict:
        return appnav.refresh_status(hub, live.view())

    @app.get("/api/game-card")
    def game_card_route(fixture_id: str) -> dict:
        found = _find_fixture(fixture_id)
        if found is None:
            raise HTTPException(status_code=404, detail=f"Fixture not found: {fixture_id}")
        return appnav.game_card(found)

    @app.get("/api/quick-peek")
    def quick_peek_route(fixture_id: str) -> dict:
        return appnav.quick_peek(fixture_id, _all_fixtures())

    @app.get("/api/position")
    def position_get_route() -> dict:
        return appnav.last_position()

    @app.post("/api/position")
    async def position_post_route(request: Request) -> dict:
        body = await _body(request)
        return appnav.save_position(body.get("view") or "", body.get("fixture_id"))

    @app.get("/api/home-screen-help")
    def home_screen_help_route() -> dict:
        return appnav.home_screen_help()

    @app.post("/api/voice-nav")
    async def voice_nav_route(request: Request) -> dict:
        return appnav.voice_nav(str((await _body(request)).get("transcript") or ""))

    @app.get("/api/widget")
    def widget_route() -> dict:
        return appnav.widget_data(_all_fixtures(), live.view().get("events") or [],
                                  safe_acca.safe_acca(candidates(hub, wait=False)))

    @app.get("/api/calendar-events")
    def calendar_events_route(team: list[str] | None = None) -> list[dict]:
        return appnav.calendar_events(_all_fixtures(), team)

    @app.get("/api/where-to-watch")
    def where_to_watch_route(fixture_id: str) -> dict:
        found = _find_fixture(fixture_id)
        if found is None:
            raise HTTPException(status_code=404, detail=f"Fixture not found: {fixture_id}")
        return appnav.where_to_watch(found)

    @app.get("/api/private-key/status")
    def private_key_status_route() -> dict:
        return appnav.private_api_key_status()

    @app.post("/api/private-key/auth")
    async def private_key_auth_route(request: Request) -> dict:
        return {"ok": appnav.api_key_auth(str((await _body(request)).get("key") or ""))}

    @app.get("/api/backup/status")
    def backup_status_route() -> dict:
        return appnav.backup_status()

    @app.post("/api/backup/run")
    async def backup_run_route(request: Request) -> dict:
        return appnav.run_backup(bool((await _body(request)).get("force")))

    @app.get("/api/share-card")
    def share_card_route(fixture_id: str) -> dict:
        found = _find_fixture(fixture_id)
        if found is None:
            raise HTTPException(status_code=404, detail=f"Fixture not found: {fixture_id}")
        return appnav.share_card(found)

    @app.get("/api/sections/buttons")
    def sections_buttons_route(league: list[str] | None = None,
                               sport: list[str] | None = None) -> dict:
        return appnav.section_buttons(league, sport)

    @app.post("/api/sections/filter")
    async def sections_filter_route(request: Request) -> list:
        body = await _body(request)
        try:
            return appnav.apply_filter(body.get("section") or "", body.get("filter") or {},
                                       body.get("items") or [])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


def _form_letters(sport_obj, competition: str | None, team: str | None) -> list:
    """Last-5 W/D/L letters for the 100-Check engine, from real matches."""
    if sport_obj is None or not team:
        return []
    rows = [m for m in getattr(sport_obj, "matches", [])
            if (not competition or m["competition"] == competition)
            and (m["home"] == team or m["away"] == team)][-5:]
    out = []
    for m in rows:
        scored, conceded = (m["hg"], m["ag"]) if m["home"] == team else (m["ag"], m["hg"])
        out.append("W" if scored > conceded else "L" if scored < conceded else "D")
    return out


def _ready(hub: Hub) -> None:
    if not hub.loaded:
        raise HTTPException(status_code=503, detail="Updating data. This refreshes by itself.", headers={"Retry-After": "30"})


def _restore() -> None:
    storage.init()
    snapshot.load()
    n = load_cached_candidates()
    log.info("restored %s God Mode candidates; storage %s", n, storage.status()["backend"])


def _self_ping() -> dict:
    """Self-ping: while the app is running, call its own /healthz every
    60 seconds so the instance stays warm between outside pings.

    Uses the public URL so the request counts as inbound traffic. A 401
    would be fine too; /healthz is public. Returns {"status", "detail"}
    and records the result in the self-heal health log — never raises, so
    a failed ping can never crash the tick. /api/keepalive is not called
    here: it only returns the keep-alive status and has no side effect,
    so pinging it would add a second call for nothing.

    Honest limit: this only runs while the app is running. Once Render's
    free tier has spun the service down, its own code is not running, so
    nothing inside it can ping it awake — the outside 1-minute ping is
    what wakes it. See app.selfheal.SELF_PING_NOTE."""
    import os

    import httpx

    from app import selfheal as _selfheal

    base = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not base:
        result = {"status": "skipped",
                  "detail": "No RENDER_EXTERNAL_URL set, so there is no public URL to ping (local run)."}
        _selfheal.record_self_ping(result["status"], result["detail"])
        return result
    try:
        resp = httpx.get(f"{base}/healthz", timeout=10)
        if 200 <= resp.status_code < 400:
            result = {"status": "ok", "detail": f"/healthz answered {resp.status_code}."}
        else:
            result = {"status": "failed", "detail": f"/healthz answered {resp.status_code}."}
    except Exception as exc:  # noqa: BLE001
        result = {"status": "failed", "detail": f"self ping failed: {type(exc).__name__}."}
    _selfheal.record_self_ping(result["status"], result["detail"])
    if result["status"] != "ok":
        log.info("self ping %s: %s", result["status"], result["detail"])
    return result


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
    # Self-heal: health check + safe auto-remedies every cycle. It must
    # never break the cycle — a failed check is logged, not raised.
    try:
        from app import selfheal as _selfheal

        sports = {sid: sport.describe() for sid, sport in hub.snapshot().items()}
        _selfheal.health_check(sports, hub.loaded)
    except Exception:  # noqa: BLE001
        log.exception("self-heal health check failed")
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
        graded = accuracy.grade_finished(hub)
        # SUPER AI Teacher learns from the newly graded games every cycle.
        from app import superteacher as _teacher

        _teacher.teach_from_accuracy()
        if graded:
            fastupdate.record_event("health", None, {"kind": "graded", "graded": graded})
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
