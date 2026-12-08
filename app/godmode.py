"""God Mode, value finder, odds movement, tracker with CLV, H2H/form and the match simulator.

Everything here sits on top of the sport modules and RDK AI. Probabilities are
estimates: the copy in the UI says "high-confidence picks, not guarantees".
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import numpy as np

from app import snapshot, storage, weather
from app.config import settings
from app.rdk_ai.runtime import RDK

log = logging.getLogger("rdk.godmode")
UTC = timezone.utc
CACHE_SECONDS = 1900  # the background cycle refreshes every 30 minutes
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "candidates": []}
_build_lock = threading.Lock()


# ------------------------------------------------------------------ helpers
def _now() -> datetime:
    return datetime.now(UTC)


def _parse_start(value) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text[:10])
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def american_to_decimal(value) -> float | None:
    try:
        ml = float(value)
    except (TypeError, ValueError):
        return None
    if 1.01 < ml < 30:  # already decimal
        return ml
    if ml >= 100:
        return 1 + ml / 100
    if ml <= -100:
        return 1 + 100 / -ml
    return None


def _json_path(name: str):
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    return settings.cache_dir / name


def _read(name: str, default):
    return storage.read(name, default)


def _write(name: str, value) -> None:
    storage.write(name, value)


def kelly(prob: float, odds: float | None, fraction: float = 0.25, cap: float = 0.05) -> float:
    """Fraction of bankroll to stake. 0 when there is no edge."""
    if not odds or odds <= 1:
        return 0.0
    b = odds - 1
    full = (b * prob - (1 - prob)) / b
    return round(max(0.0, min(cap, full * fraction)), 4)


def _selection(base: dict, market: str, label: str, key: str, prob: float, *, avg=None, best=None, source="model") -> dict:
    prob = float(min(max(prob, 0.0), 1.0))
    price = best or avg
    edge = prob * price - 1 if price else None
    return {
        **base,
        "market": market,
        "selection": label,
        "key": key,
        "probability": round(prob, 4),
        "fair_odds": round(1 / prob, 2) if prob > 0 else None,
        "book_odds": round(avg, 2) if avg else None,
        "best_odds": round(best, 2) if best else None,
        "edge": round(edge, 4) if edge is not None else None,
        "kelly_quarter": kelly(prob, price),
        "source": source,
    }


# ------------------------------------------------------------------ candidates
def _football_candidates(sport, fixture, pred: dict, when: datetime) -> list[dict]:
    base = _base(sport, fixture, pred)
    outcomes = {o["key"]: o["probability"] for o in pred.get("outcomes", [])}
    matrix = np.array((pred.get("score_matrix") or {}).get("probabilities") or [[1.0]])
    n = matrix.shape[0]
    tot = np.add.outer(np.arange(n), np.arange(n))
    dc_over15 = float(matrix[tot >= 2].sum())
    dc_over25 = float(matrix[tot >= 3].sum())
    dc_btts = float(matrix[1:, 1:].sum())
    home_name, away_name = fixture.home, fixture.away
    try:
        home_name = sport.index.resolve(fixture.home).name
        away_name = sport.index.resolve(fixture.away).name
    except Exception:  # noqa: BLE001
        pass
    meta = (fixture.extra or {}).get("meta") or {}
    wx = None
    st_home = (RDK.context.stadiums.get(home_name) if RDK.context else None) or {}
    if st_home:
        wx = weather.get(st_home["lat"], st_home["lon"], when.date())
    ai = RDK.football(home_name, away_name, when.date(), odds=fixture.odds, over_odds=(fixture.extra or {}).get("ou"),
                      league=fixture.competition_id, referee=meta.get("referee", ""), wx=wx)
    source = "RDK AI ensemble" if ai else "Dixon-Coles"
    ph, pd, pa = outcomes.get("home", 0), outcomes.get("draw", 0), outcomes.get("away", 0)
    o15, o25, btts = dc_over15, dc_over25, dc_btts
    if ai:
        # Ensemble: RDK AI (gradient boosting) weighted with Dixon-Coles + market blend.
        w = AI_WEIGHT
        ph, pd, pa = (w * ai["home"] + (1 - w) * ph, w * ai["draw"] + (1 - w) * pd, w * ai["away"] + (1 - w) * pa)
        tot3 = ph + pd + pa or 1.0
        ph, pd, pa = ph / tot3, pd / tot3, pa / tot3
        o15 = w * ai.get("over15", o15) + (1 - w) * o15
        o25 = w * ai.get("over25", o25) + (1 - w) * o25
        btts = w * ai.get("btts", btts) + (1 - w) * btts
    best = (fixture.extra or {}).get("best") or {}
    avg = fixture.odds or (None, None, None)
    home, away = pred["home"], pred["away"]
    out = [
        _selection(base, "Match winner", f"{home} to win", "home", ph, avg=avg[0], best=best.get("home"), source=source),
        _selection(base, "Match winner", "Draw", "draw", pd, avg=avg[1], best=best.get("draw"), source=source),
        _selection(base, "Match winner", f"{away} to win", "away", pa, avg=avg[2], best=best.get("away"), source=source),
        _selection(base, "Double chance", f"{home} or draw (1X)", "1X", ph + pd, source=source),
        _selection(base, "Double chance", f"{away} or draw (X2)", "X2", pa + pd, source=source),
        _selection(base, "Double chance", "Either team wins (12)", "12", ph + pa, source=source),
        _selection(base, "Goals 1.5", "Over 1.5 goals", "o15", o15, source=source),
        _selection(base, "Goals 1.5", "Under 1.5 goals", "u15", 1 - o15, source=source),
        _selection(base, "Goals 2.5", "Over 2.5 goals", "o25", o25, avg=best.get("over25_avg"), best=best.get("over25"), source=source),
        _selection(base, "Goals 2.5", "Under 2.5 goals", "u25", 1 - o25, avg=best.get("under25_avg"), best=best.get("under25"), source=source),
        _selection(base, "Both teams to score", "BTTS: Yes", "btts_y", btts, source=source),
        _selection(base, "Both teams to score", "BTTS: No", "btts_n", 1 - btts, source=source),
    ]
    # Asian handicap and extra goal lines from the Dixon-Coles score grid (draw-no-bet uses the ensemble).
    diff = np.subtract.outer(np.arange(n), np.arange(n))
    if n > 1:
        dnb = ph / (ph + pa) if (ph + pa) else None
        if dnb:
            out.append(_selection(base, "Asian handicap", f"{home} 0 (draw no bet)", "ah_h0", dnb, source=source))
            out.append(_selection(base, "Asian handicap", f"{away} 0 (draw no bet)", "ah_a0", 1 - dnb, source=source))
        out.append(_selection(base, "Asian handicap", f"{home} -1.5", "ah_h-1.5", float(matrix[diff >= 2].sum()), source="Dixon-Coles"))
        out.append(_selection(base, "Asian handicap", f"{away} +1.5", "ah_a+1.5", float(matrix[diff <= 1].sum()), source="Dixon-Coles"))
        out.append(_selection(base, "Asian handicap", f"{away} -1.5", "ah_a-1.5", float(matrix[diff <= -2].sum()), source="Dixon-Coles"))
        out.append(_selection(base, "Asian handicap", f"{home} +1.5", "ah_h+1.5", float(matrix[diff >= -1].sum()), source="Dixon-Coles"))
        o35 = float(matrix[tot >= 4].sum())
        out.append(_selection(base, "Goals 3.5", "Over 3.5 goals", "o35", o35, source="Dixon-Coles"))
        out.append(_selection(base, "Goals 3.5", "Under 3.5 goals", "u35", 1 - o35, source="Dixon-Coles"))
    if ai:
        for key, market, label, line in (("corners_o95", "Corners", "corners", 9.5), ("corners_o105", "Corners", "corners", 10.5),
                                         ("cards_o35", "Cards", "cards", 3.5), ("cards_o45", "Cards", "cards", 4.5),
                                         ("fh_o05", "First half goals", "first-half goals", 0.5), ("fh_o15", "First half goals", "first-half goals", 1.5),
                                         ("sh_o15", "Second half goals", "second-half goals", 1.5)):
            if key in ai:
                out.append(_selection(base, market, f"Over {line} {label}", key, ai[key], source="RDK AI"))
                out.append(_selection(base, market, f"Under {line} {label}", key.replace("_o", "_u"), 1 - ai[key], source="RDK AI"))
    sharp = _sharp_lookup(sport, fixture, when)
    if sharp:
        for sel in out:
            if sel["market"] == "Match winner":
                name = {"home": sharp["names"][0], "away": sharp["names"][1], "draw": "Draw"}[sel["key"]]
                row = sharp["h2h"].get(name) or {}
                sel["pinnacle_odds"] = row.get("pinnacle")
                sel["sharp_prob"] = row.get("sharp_prob")
                if row.get("best") and (not sel.get("best_odds") or row["best"] > sel["best_odds"]):
                    sel["best_odds"] = round(row["best"], 2)
                    sel["best_book"] = row.get("best_book")
                    price = sel["best_odds"]
                    sel["edge"] = round(sel["probability"] * price - 1, 4)
                    sel["kelly_quarter"] = kelly(sel["probability"], price)
    return out


_SHARP: dict = {"index": {}, "at": 0.0}


def _sharp_index(hub) -> None:
    """Index The Odds API events by (sport, date, home key, away key) once per build."""
    from app.integrations import odds_api

    index = {}
    if odds_api.enabled():
        for e in odds_api.events():
            sport = hub.get(e.get("sport") or "")
            if sport is None or not e.get("start"):
                continue
            try:
                hk, ak = sport.index.key_of(e["home"]), sport.index.key_of(e["away"])
            except Exception:  # noqa: BLE001
                continue
            summary = odds_api.summarise(e)
            summary["names"] = (e["home"], e["away"])
            index[(sport.id, e["start"][:10], hk, ak)] = summary
    _SHARP["index"] = index


def _sharp_lookup(sport, fixture, when: datetime) -> dict | None:
    if not _SHARP["index"]:
        return None
    try:
        hk, ak = sport.index.key_of(fixture.home), sport.index.key_of(fixture.away)
    except Exception:  # noqa: BLE001
        return None
    for day in (when.date(), when.date() - timedelta(days=1), when.date() + timedelta(days=1)):
        hit = _SHARP["index"].get((sport.id, day.isoformat(), hk, ak))
        if hit:
            return hit
    return None


def _base(sport, fixture, pred: dict) -> dict:
    return {
        "sport": sport.id,
        "sport_name": sport.name,
        "fixture_id": fixture.id,
        "competition": pred.get("competition_name") or fixture.competition_name,
        "start_time": fixture.start_time,
        "home": pred.get("home") or fixture.home,
        "away": pred.get("away") or fixture.away,
    }


def _other_candidates(sport, fixture, pred: dict, when: datetime) -> list[dict]:
    base = _base(sport, fixture, pred)
    outcomes = pred.get("outcomes", [])
    probs = {o["key"]: o["probability"] for o in outcomes}
    source = "Elo model"
    extra = fixture.extra or {}
    ml = extra.get("moneyline") or (None, None)
    dec = (american_to_decimal(ml[0]), american_to_decimal(ml[1])) if ml else (None, None)
    if set(probs) == {"home", "away"}:
        ai = RDK.generic(sport.id, fixture.home, fixture.away, when.date(), neutral=bool(extra.get("neutral")),
                         odds=dec if all(dec) else None)
        if ai is not None:
            p_home = AI_WEIGHT * ai + (1 - AI_WEIGHT) * probs["home"]
            probs = {"home": p_home, "away": 1 - p_home}
            source = "RDK AI ensemble"
    out = []
    for o in outcomes:
        key = o["key"]
        price = dec[0] if key == "home" else dec[1] if key == "away" else None
        label = "Draw" if key == "draw" else f"{o['label']} to win"
        out.append(_selection(base, "Winner", label, key, probs.get(key, o["probability"]), avg=price, source=source))
    return out


AI_WEIGHT = 0.7  # share of RDK AI in the ensemble; the rest is Dixon-Coles/market or Elo

MAX_EDGE = 0.5

SKIP_SPORTS = {"boxing", "mma", "ufc"}


def building() -> bool:
    return _build_lock.locked()


def candidates(hub, days: int = 7, force: bool = False, wait: bool = True) -> list[dict]:
    """All priced selections for the next `days`.

    Building them predicts every fixture, which takes minutes on a small free
    instance, so requests pass wait=False: they get the last list at once and,
    if it is stale or missing, a rebuild starts in the background.
    """
    with _lock:
        fresh = _cache["candidates"] and time.time() - _cache["at"] < CACHE_SECONDS
        if not force and fresh:
            return _cache["candidates"]
        cached = _cache["candidates"]
    if not wait:
        if not building():
            threading.Thread(target=candidates, args=(hub, days, True, True), daemon=True).start()
        return cached
    with _build_lock:
        with _lock:
            if not force and _cache["candidates"] and time.time() - _cache["at"] < CACHE_SECONDS:
                return _cache["candidates"]
        return _build(hub, days)


def load_cached() -> int:
    """Boot: restore the last God Mode list so it shows at once while fresh data loads."""
    saved = _read("godmode_candidates.json", {})
    rows = saved.get("candidates") or []
    now = _now()
    keep = []
    for c in rows:
        start = _parse_start(c.get("start_time") or c.get("start") or "")
        if start is None or start >= now - timedelta(minutes=5):
            keep.append(c)
    with _lock:
        if not _cache["candidates"] and keep:
            _cache["candidates"] = keep
            # Marked stale so the first request after data loads triggers a rebuild.
            _cache["at"] = min(float(saved.get("at") or 0), time.time() - CACHE_SECONDS - 1)
            _cache["restored_at"] = saved.get("at")
    return len(keep)


def _build(hub, days: int) -> list[dict]:
    if not getattr(hub, "loaded", True) or not hub.snapshot():
        # Never replace a restored list with an empty one built before data exists.
        return _cache["candidates"]
    now = _now()
    horizon = now + timedelta(days=days)
    found: list[dict] = []
    try:
        _sharp_index(hub)
    except Exception as exc:  # noqa: BLE001
        log.info("sharp index failed: %s", exc)
    try:
        football = hub.get("football")
        if football is not None and RDK.context is not None:
            pts = []
            for fx in getattr(football, "fixtures", []) or []:
                st = RDK.context.stadiums.get(fx.home)
                if st:
                    pts.append((st["lat"], st["lon"]))
            weather.prefetch(pts)
    except Exception as exc:  # noqa: BLE001
        log.info("weather prefetch failed: %s", exc)
    for sport in hub.snapshot().values():
        # Combat sports use a low-confidence record comparison that looks fighters
        # up on the web one by one, so they never belong in a 70%+ list.
        if sport.id in SKIP_SPORTS or getattr(sport, "sport_key", "") in SKIP_SPORTS:
            continue
        sport_started = time.time()
        predicted = 0
        for fixture in list(getattr(sport, "fixtures", []) or []):
            if time.time() - sport_started > 300 or predicted >= 300:
                log.info("god mode: budget hit for %s after %s fixtures", sport.id, predicted)
                break
            start = _parse_start(fixture.start_time)
            if start is None or start < now - timedelta(minutes=5) or start > horizon:
                continue
            predicted += 1
            try:
                pred = sport.predict(fixture_id=fixture.id)
            except Exception:  # noqa: BLE001
                continue
            try:
                snapshot.put(f"/api/predict/{sport.id}/{fixture.id}", pred)
            except Exception:  # noqa: BLE001
                pass
            try:
                if sport.id == "football":
                    found.extend(_football_candidates(sport, fixture, pred, start))
                else:
                    found.extend(_other_candidates(sport, fixture, pred, start))
            except Exception as exc:  # noqa: BLE001
                log.info("candidate build failed for %s: %s", fixture.id, exc)
        log.info("god mode: %s candidates built in %.1fs", sport.id, time.time() - sport_started)
    found.sort(key=lambda c: -c["probability"])
    with _lock:
        _cache["candidates"] = found
        _cache["at"] = time.time()
        _cache.pop("restored_at", None)
    try:
        from app.memtrim import trim

        trim()
        _write("godmode_candidates.json", {"at": _cache["at"], "candidates": found})
    except Exception as exc:  # noqa: BLE001
        log.info("could not persist candidates: %s", exc)
    return found


def god_mode(hub, threshold: float = 0.70, days: int = 7) -> dict:
    threshold = min(max(threshold, 0.60), 0.90)
    cands = candidates(hub, days, wait=False)
    picks = [c for c in cands if c["probability"] >= threshold and c["key"] != "draw"]
    # Log every qualifying pick for the tracker, but show one per fixture and market
    # (the strongest), so e.g. four Asian-handicap lines on one game don't crowd the list.
    log_picks(picks)
    best: dict = {}
    for c in picks:
        k = (c.get("fixture_id"), c.get("market"))
        if k not in best or c["probability"] > best[k]["probability"]:
            best[k] = c
    picks = sorted(best.values(), key=lambda c: -c["probability"])
    try:
        from app.extras import pick_interval

        report = (RDK.summary().get("sports", {}).get("football", {}) or {}).get("report", {}) or {}
        for p in picks[:400]:
            if p.get("sport") == "football" and "interval" not in p:
                iv = pick_interval(p, report)
                if iv:
                    p["interval"] = iv
    except Exception as exc:  # noqa: BLE001
        log.info("intervals failed: %s", exc)
    return {"threshold": threshold, "count": len(picks), "picks": picks[:400], "generated": _now().isoformat(),
            "building": building(), "built_at": _cache.get("restored_at") or _cache["at"] or None,
            "stale": bool(_cache.get("restored_at"))}


def value_bets(hub, min_edge: float = 0.03, days: int = 7) -> dict:
    # Edges above 50% almost always mean a stale or mis-keyed price, not a real
    # opportunity, so they are left out rather than shown as "value".
    rows = [c for c in candidates(hub, days, wait=False)
            if c["edge"] is not None and min_edge <= c["edge"] <= MAX_EDGE and c["probability"] >= 0.2]
    rows.sort(key=lambda c: -c["edge"])
    return {"min_edge": min_edge, "count": len(rows), "bets": rows[:150], "building": building() or not getattr(hub, "loaded", True),
            "note": "Edge = model probability x best available price - 1. Football prices are football-data.co.uk averages and best prices; US sports use ESPN moneylines."}


# ------------------------------------------------------------------ odds movement
def snapshot_odds(hub) -> int:
    """Record current prices. Runs in the background every 30 minutes."""
    history = _read("odds_history.json", {})
    stamp = _now().isoformat(timespec="minutes")
    count = 0
    for sport in hub.snapshot().values():
        for fixture in getattr(sport, "fixtures", []) or []:
            prices = None
            if fixture.odds:
                prices = list(fixture.odds)
            elif (fixture.extra or {}).get("moneyline"):
                ml = fixture.extra["moneyline"]
                prices = [american_to_decimal(ml[0]), None, american_to_decimal(ml[1])]
            if not prices or not any(prices):
                continue
            series = history.setdefault(fixture.id, {"label": f"{fixture.home} v {fixture.away}", "sport": sport.id,
                                                     "start": fixture.start_time, "home": fixture.home, "away": fixture.away, "points": []})
            if not series["points"] or series["points"][-1][1:] != prices:
                series["points"].append([stamp, *prices])
                series["points"] = series["points"][-60:]
            count += 1
    cutoff = (_now() - timedelta(days=10)).isoformat()
    history = {k: v for k, v in history.items() if (v.get("start") or "9") >= cutoff}
    _write("odds_history.json", history)
    meta = _read("odds_meta.json", {"first": stamp})
    meta["last"] = stamp
    meta.setdefault("first", stamp)
    _write("odds_meta.json", meta)
    return count


def odds_moves(limit: int = 60) -> dict:
    history = _read("odds_history.json", {})
    meta = _read("odds_meta.json", {})
    moves = []
    for fid, series in history.items():
        points = series.get("points") or []
        if len(points) < 2:
            continue
        first, last = points[0], points[-1]
        for idx, label in ((1, series["home"]), (2, "Draw"), (3, series["away"])):
            a, b = first[idx], last[idx]
            if not a or not b:
                continue
            change = b / a - 1
            if abs(change) >= 0.03:
                moves.append({"fixture_id": fid, "match": series["label"], "sport": series.get("sport"), "start": series.get("start"),
                              "selection": label, "from": a, "to": b, "change": round(change, 4),
                              "type": "steam" if change <= -0.08 else "drop" if change < 0 else "drift", "since": first[0]})
    moves.sort(key=lambda m: m["change"])
    span_hours = None
    if meta.get("first") and meta.get("last"):
        span_hours = round((_parse_start(meta["last"]) - _parse_start(meta["first"])).total_seconds() / 3600, 1)
    return {"moves": moves[:limit], "fixtures_tracked": len(history), "history_hours": span_hours,
            "note": "Snapshots live on the server's temporary disk and restart from zero after a redeploy or sleep, so history may be short."}


def closing_price(fixture_id: str, key: str) -> float | None:
    series = _read("odds_history.json", {}).get(fixture_id)
    if not series or not series.get("points"):
        return None
    idx = {"home": 1, "draw": 2, "away": 3}.get(key)
    if idx is None:
        return None
    start = _parse_start(series.get("start"))
    points = [p for p in series["points"] if start is None or _parse_start(p[0]) <= start]
    return points[-1][idx] if points and points[-1][idx] else None


# ------------------------------------------------------------------ tracker
def log_picks(picks: list[dict]) -> None:
    store = _read("pick_log.json", {})
    changed = False
    stamp = _now().isoformat(timespec="minutes")
    for p in picks:
        if p["probability"] < 0.70:
            continue
        key = f"{p['fixture_id']}|{p['key']}"
        if key in store:
            continue
        store[key] = {k: p[k] for k in ("sport", "sport_name", "fixture_id", "competition", "start_time", "home", "away",
                                        "market", "selection", "key", "probability", "source")}
        store[key].update({"logged_at": stamp, "pick_odds": p.get("best_odds") or p.get("book_odds"), "result": None})
        changed = True
    if changed:
        _write("pick_log.json", store)


def _settle_one(pick: dict, hs: float, as_: float) -> bool:
    key = pick["key"]
    total = hs + as_
    return {
        "home": hs > as_, "away": as_ > hs, "draw": hs == as_,
        "1X": hs >= as_, "X2": as_ >= hs, "12": hs != as_,
        "o15": total > 1.5, "u15": total < 1.5, "o25": total > 2.5, "u25": total < 2.5,
        "btts_y": hs > 0 and as_ > 0, "btts_n": not (hs > 0 and as_ > 0),
    }.get(key, False)


def _results_index(hub) -> dict:
    index = {}
    for sport in hub.snapshot().values():
        matches = getattr(sport, "matches", []) or []
        if not isinstance(matches, list):
            continue
        for m in matches:
            if not isinstance(m, dict) or m.get("hg") is None:
                continue
            index[(sport.id, str(m["date"])[:10], m["home"], m["away"])] = (m["hg"], m["ag"], m.get("close"))
        for g in getattr(sport, "games", []) or []:
            if g.hs is not None:
                index[(sport.id, str(g.date)[:10], g.home, g.away)] = (g.hs, g.as_, None)
    return index


def settle(hub) -> int:
    store = _read("pick_log.json", {})
    if not store:
        return 0
    index = _results_index(hub)
    settled = 0
    now = _now()
    for pick in store.values():
        if pick.get("result") is not None:
            continue
        start = _parse_start(pick.get("start_time"))
        if start is None or now < start + timedelta(hours=2, minutes=30):
            continue
        if pick.get("closing_odds") is None:
            pick["closing_odds"] = closing_price(pick["fixture_id"], pick["key"])
        found = None
        for delta in (0, -1, 1):
            day = (start + timedelta(days=delta)).date().isoformat()
            found = index.get((pick["sport"], day, pick["home"], pick["away"]))
            if found:
                break
        if found:
            hs, as_, close = found
            pick["score"] = f"{int(hs)}-{int(as_)}"
            pick["result"] = "won" if _settle_one(pick, hs, as_) else "lost"
            if close and pick["key"] in {"home", "draw", "away"}:
                pick["closing_odds"] = close[{"home": 0, "draw": 1, "away": 2}[pick["key"]]]
            settled += 1
        elif now > start + timedelta(days=6):
            pick["result"] = "void"
            settled += 1
    if settled:
        _write("pick_log.json", store)
    return settled


def tracker(hub) -> dict:
    settle(hub)
    store = list(_read("pick_log.json", {}).values())
    done = [p for p in store if p.get("result") in {"won", "lost"}]

    def rate(rows):
        n = len(rows)
        w = sum(1 for r in rows if r["result"] == "won")
        return {"n": n, "won": w, "hit_rate": round(w / n, 4) if n else None}

    per_market, per_sport = defaultdict(list), defaultdict(list)
    clv = []
    for p in done:
        per_market[p["market"]].append(p)
        per_sport[p["sport_name"]].append(p)
        if p.get("pick_odds") and p.get("closing_odds"):
            p["clv"] = round(p["pick_odds"] / p["closing_odds"] - 1, 4)
            clv.append(p["clv"])
    stats = RDK.stats.get("sports", {})
    return {
        "live": {"overall": rate(done), "per_market": {k: rate(v) for k, v in per_market.items()},
                 "per_sport": {k: rate(v) for k, v in per_sport.items()},
                 "pending": sum(1 for p in store if p.get("result") is None), "mean_clv": round(float(np.mean(clv)), 4) if clv else None},
        "recent": sorted(store, key=lambda p: p.get("start_time") or "", reverse=True)[:80],
        "backtest": backtest_summary(stats),
        "note": "Live picks are kept on the server's temporary disk, which is wiped on redeploys, so the backtest is the long-run number.",
    }


def backtest_summary(stats: dict) -> dict:
    out = {}
    fb = (stats.get("football") or {}).get("report") or {}
    if fb:
        out["football"] = {
            "test_from": fb.get("test_from"), "matches": fb.get("test_n"),
            "result_70": fb.get("result", {}), "double_chance_70": fb.get("double_chance_70"),
            "over15_70": (fb.get("over15") or {}).get("either_side_70"), "over25_70": (fb.get("over25") or {}).get("either_side_70"),
            "btts_70": (fb.get("btts") or {}).get("either_side_70"), "market_baseline": fb.get("market_baseline_result"),
            "betting": fb.get("result_70_betting"), "value": fb.get("value_5pct_best_odds"),
        }
    for sid, entry in stats.items():
        if sid == "football" or "report" not in entry:
            continue
        rep = entry["report"]
        out[sid] = {"test_from": rep.get("test_from"), "matches": rep.get("test_n"), "rdk_ai": rep.get("rdk_ai"), "elo": rep.get("elo_baseline")}
    return out


# ------------------------------------------------------------------ match centre
def _team_rows(sport, team: str) -> list[tuple]:
    rows = []
    for m in getattr(sport, "matches", []) or []:
        if m.get("hg") is None or team not in (m["home"], m["away"]):
            continue
        rows.append((str(m["date"])[:10], m["home"], m["away"], m["hg"], m["ag"], m))
    for g in getattr(sport, "games", []) or []:
        if g.hs is None or team not in (g.home, g.away):
            continue
        rows.append((str(g.date)[:10], g.home, g.away, g.hs, g.as_, {}))
    rows.sort(key=lambda r: r[0])
    return rows


def _resolve(sport, name: str) -> str:
    try:
        return sport.index.resolve(name).name
    except Exception:  # noqa: BLE001
        return name


def match_centre(hub, sport_id: str, home: str, away: str) -> dict:
    sport = hub.get(sport_id)
    if sport is None:
        return {"error": "Sport not loaded"}
    home, away = _resolve(sport, home), _resolve(sport, away)

    def summary(team: str) -> dict:
        rows = _team_rows(sport, team)
        last = rows[-10:]
        form = []
        gf = ga = 0.0
        home_rows = [r for r in rows[-40:] if r[1] == team]
        away_rows = [r for r in rows[-40:] if r[2] == team]
        corners, cards = [], []
        for d, h, a, hs, as_, m in reversed(last):
            mine, theirs = (hs, as_) if h == team else (as_, hs)
            gf += mine; ga += theirs
            res = "W" if mine > theirs else "L" if mine < theirs else "D"
            form.append({"date": d, "opponent": a if h == team else h, "venue": "H" if h == team else "A",
                         "score": f"{int(mine)}-{int(theirs)}", "result": res})
        for d, h, a, hs, as_, m in rows[-10:]:
            if m.get("hc") is not None:
                corners.append(m["hc"] if h == team else m["ac"])
            if m.get("hy") is not None:
                cards.append((m["hy"] + 2 * (m.get("hr") or 0)) if h == team else (m["ay"] + 2 * (m.get("ar") or 0)))

        def split(rs, as_home):
            if not rs:
                return None
            w = sum(1 for r in rs if (r[3] > r[4]) == as_home and r[3] != r[4])
            gfor = sum(r[3] if as_home else r[4] for r in rs) / len(rs)
            gag = sum(r[4] if as_home else r[3] for r in rs) / len(rs)
            return {"games": len(rs), "win_rate": round(w / len(rs), 3), "for": round(gfor, 2), "against": round(gag, 2)}

        n = max(len(last), 1)
        over25 = sum(1 for r in last if r[3] + r[4] > 2.5) / n
        btts = sum(1 for r in last if r[3] > 0 and r[4] > 0) / n
        return {"team": team, "last10": form, "avg_for": round(gf / n, 2), "avg_against": round(ga / n, 2),
                "over25_rate": round(over25, 2), "btts_rate": round(btts, 2),
                "home": split(home_rows, True), "away": split(away_rows, False),
                "corners_avg": round(sum(corners) / len(corners), 1) if corners else None,
                "cards_avg": round(sum(cards) / len(cards), 1) if cards else None}

    h2h = []
    for d, h, a, hs, as_, m in reversed(_team_rows(sport, home)):
        if {h, a} == {home, away}:
            h2h.append({"date": d, "home": h, "away": a, "score": f"{int(hs)}-{int(as_)}"})
        if len(h2h) >= 10:
            break
    return {"sport": sport_id, "home": summary(home), "away": summary(away), "h2h": h2h,
            "source": "football-data.co.uk (corners and cards where the league file has them)" if sport_id == "football" else "Loaded results"}


def simulate(prediction: dict, sims: int = 10000, seed: int = 7) -> dict:
    """Monte Carlo from the prediction's score grid (or win probability when there is no grid)."""
    rng = np.random.default_rng(seed)
    sm = prediction.get("score_matrix") or {}
    matrix = sm.get("probabilities")
    labels = [str(x) for x in (sm.get("home_labels") or [])]
    # Only a plain 0,1,2,... goals grid can be read as exact scores.
    plain = bool(labels) and all(lab.isdigit() and int(lab) == i for i, lab in enumerate(labels))
    if matrix and (plain or not labels):
        grid = np.array(matrix, dtype=float)
        grid = grid / grid.sum()
        n = grid.shape[0]
        draws = rng.choice(n * n, size=sims, p=grid.ravel())
        hs, as_ = draws // n, draws % n
        scores = defaultdict(int)
        for h, a in zip(hs, as_):
            scores[f"{h}-{a}"] += 1
        top = sorted(scores.items(), key=lambda kv: -kv[1])[:12]
        total = hs + as_
        return {
            "sims": sims,
            "home_win": round(float(np.mean(hs > as_)), 4), "draw": round(float(np.mean(hs == as_)), 4), "away_win": round(float(np.mean(hs < as_)), 4),
            "over15": round(float(np.mean(total > 1.5)), 4), "over25": round(float(np.mean(total > 2.5)), 4), "over35": round(float(np.mean(total > 3.5)), 4),
            "btts": round(float(np.mean((hs > 0) & (as_ > 0))), 4),
            "scores": [{"score": s, "share": round(c / sims, 4)} for s, c in top],
            "goals": [{"total": int(t), "share": round(float(np.mean(total == t)), 4)} for t in range(0, 8)],
        }
    outcomes = {o["key"]: o["probability"] for o in prediction.get("outcomes", [])}
    p_home, p_draw = outcomes.get("home", 0.5), outcomes.get("draw", 0.0)
    u = rng.random(sims)
    out = {"sims": sims, "home_win": round(float(np.mean(u < p_home)), 4), "scores": [], "goals": []}
    if p_draw:
        out["draw"] = round(float(np.mean((u >= p_home) & (u < p_home + p_draw))), 4)
    out["away_win"] = round(float(np.mean(u >= p_home + p_draw)), 4)
    return out


# ---------------------------------------------------------------- Factors breakdown
_FACTOR_ROWS = [
    # group, label, home key, away key (or None for a match-level value), unit, decimals
    ("travel", "Away travel distance", None, "dist_km", "km", 0),
    ("travel", "Time zones crossed", None, "tz_gap", "h", 0),
    ("travel", "Stadium altitude", None, "elev_home", "m", 0),
    ("weather", "Rain on the day", None, "rain_mm", "mm", 1),
    ("weather", "Wind (mean)", None, "wind_kmh", "km/h", 0),
    ("weather", "Max temperature", None, "temp_max", "°C", 0),
    ("congestion", "Games in last 7 days", "n7_h", "n7_a", "", 0),
    ("congestion", "Games in last 30 days", "n30_h", "n30_a", "", 0),
    ("congestion", "Days since last away game", "since_away_h", "since_away_a", "d", 0),
    ("congestion", "Europe/cup game in last 4 days", "euro4_h", "euro4_a", "", 0),
    ("congestion", "Days of rest", "rest_all_h", "rest_all_a", "d", 0),
    ("congestion", "Home run / away run", "home_run_h", "away_run_a", "games", 0),
    ("motivation", "League position", "pos_h", "pos_a", "", 0),
    ("motivation", "Points behind top", "gap_top_h", "gap_top_a", "pts", 0),
    ("motivation", "Points from top 4", "gap_top4_h", "gap_top4_a", "pts", 0),
    ("motivation", "Points above drop", "gap_drop_h", "gap_drop_a", "pts", 0),
    ("motivation", "Nothing to play for", "dead_h", "dead_a", "", 0),
    ("referee", "Referee cards per game", None, "ref_cards", "", 1),
    ("referee", "Referee home-win bias", None, "ref_home_bias", "", 2),
    ("manager", "Days in charge", "mgr_days_h", "mgr_days_a", "d", 0),
    ("manager", "New manager (bounce)", "new_mgr_h", "new_mgr_a", "", 0),
    ("manager", "Sack pressure", "sack_h", "sack_a", "", 2),
    ("halves", "Second-half drop-off", "h2_drop_h", "h2_drop_a", "", 2),
    ("halves", "Leads blown", "blown_h", "blown_a", "", 2),
    ("late", "Late goals scored (75'+)", "late_for_h", "late_for_a", "", 2),
    ("late", "Late goals conceded (75'+)", "late_against_h", "late_against_a", "", 2),
    ("setpiece", "Corners for per game", "corn_f_h", "corn_f_a", "", 1),
    ("setpiece", "Cards per game", "card_f_h", "card_f_a", "", 1),
]
_GROUP_NAMES = {"travel": "Travel & altitude", "weather": "Weather", "congestion": "Fixture congestion",
                "motivation": "Motivation (league table)", "referee": "Referee", "manager": "Manager",
                "halves": "Second-half patterns", "late": "Late goals", "setpiece": "Corners & cards form"}


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def football_factors(hub, fixture_id: str) -> dict:
    """Every prediction factor for one fixture, and which ones the model actually uses."""
    sport = hub.get("football")
    fixture = next((f for f in (getattr(sport, "fixtures", []) or []) if f.id == fixture_id), None) if sport else None
    if fixture is None:
        return {"available": False, "reason": "fixture not found"}
    if RDK.context is None:
        return {"available": False, "reason": "context tables not loaded"}
    when = _parse_start(fixture.start_time) or _now()
    home, away = fixture.home, fixture.away
    try:
        home = sport.index.resolve(fixture.home).name
        away = sport.index.resolve(fixture.away).name
    except Exception:  # noqa: BLE001
        pass
    meta = (fixture.extra or {}).get("meta") or {}
    st = RDK.context.stadiums.get(home) or {}
    wx = weather.get(st["lat"], st["lon"], when.date()) if st else None
    cf = RDK.context_features(home, away, when.date(), fixture.competition_id, referee=meta.get("referee", ""), wx=wx) or {}
    bundle = RDK._bundle("football") or {}
    used = set(bundle.get("context_groups") or [])
    if bundle.get("extra_features"):
        used_extra = True
    else:
        used_extra = False
    report = (RDK.summary().get("sports", {}).get("football", {}) or {}).get("report", {}) or {}
    sel = (report.get("feature_selection") or {}).get("groups", {})
    groups: dict[str, dict] = {}
    for group, label, hk, ak, unit, dec in _FACTOR_ROWS:
        hv = _num(cf.get(hk)) if hk else None
        av = _num(cf.get(ak))
        if hv is None and av is None:
            continue
        g = groups.setdefault(group, {"id": group, "name": _GROUP_NAMES[group],
                                      "used": (group in used) if group != "setpiece" else used_extra,
                                      "val_ll_delta": (sel.get(group) or {}).get("mean_delta"), "rows": []})
        g["rows"].append({"label": label, "home": None if hv is None else round(hv, dec),
                          "away": None if av is None else round(av, dec), "unit": unit, "match_level": hk is None})
    return {"available": True, "fixture_id": fixture_id, "home": fixture.home, "away": fixture.away,
            "kickoff": fixture.start_time, "referee": meta.get("referee") or None,
            "venue": {"club": st.get("club"), "lat": st.get("lat"), "lon": st.get("lon"), "elevation_m": st.get("elev")} if st else None,
            "weather": (dict(zip(("rain_mm", "wind_kmh", "temp_max", "temp_min"), wx)) if isinstance(wx, (list, tuple)) else wx),
            "groups": list(groups.values()),
            "note": "Groups marked 'used' passed the out-of-sample test (lower log loss on rolling validation seasons); "
                    "the rest are shown for context only."}
