"""Match-day weather for a ground: Open-Meteo forecast (free, no key), MET Norway as fallback.

Returns the same daily numbers the models were trained on (Meteostat daily):
rain (mm), mean wind (km/h), max and min temperature (C).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from datetime import date, datetime

import httpx

log = logging.getLogger("rdk.weather")
_cache: dict[tuple, tuple] = {}
_fetched: dict[tuple, float] = {}
_lock = threading.Lock()
UA = {"User-Agent": "RDK-BETS/1.0 (https://github.com/rik95578-sudo/rdk-bets)"}
TTL = 3 * 3600
status = {"source": None, "error": None}


def _key(lat: float, lon: float) -> tuple:
    return (round(lat, 2), round(lon, 2))


def _daily_from_hourly(times, rain, wind, temp) -> dict:
    by = defaultdict(lambda: [0.0, [], []])
    for t, r, w, c in zip(times, rain, wind, temp):
        d = t[:10]
        if r is not None:
            by[d][0] += r
        if w is not None:
            by[d][1].append(w)
        if c is not None:
            by[d][2].append(c)
    return {d: (round(v[0], 1), round(sum(v[1]) / len(v[1]), 1) if v[1] else None,
                max(v[2]) if v[2] else None, min(v[2]) if v[2] else None) for d, v in by.items()}


def prefetch(points: list[tuple[float, float]]) -> int:
    """Fetch 8-day forecasts for many grounds in batches of 50 (one request each batch)."""
    now = time.time()
    todo = sorted({_key(*p) for p in points if p and now - _fetched.get(_key(*p), 0) > TTL})
    got = 0
    for i in range(0, len(todo), 50):
        chunk = todo[i:i + 50]
        try:
            r = httpx.get("https://api.open-meteo.com/v1/forecast", headers=UA, timeout=25, params={
                "latitude": ",".join(str(p[0]) for p in chunk), "longitude": ",".join(str(p[1]) for p in chunk),
                "hourly": "precipitation,wind_speed_10m,temperature_2m", "forecast_days": 8, "timezone": "UTC"})
            data = r.json()
            if isinstance(data, dict) and data.get("error"):
                raise RuntimeError(data.get("reason", "error"))
            items = data if isinstance(data, list) else [data]
            with _lock:
                for p, item in zip(chunk, items):
                    h = item.get("hourly") or {}
                    for d, v in _daily_from_hourly(h.get("time", []), h.get("precipitation", []), h.get("wind_speed_10m", []),
                                                   h.get("temperature_2m", [])).items():
                        _cache[(p, d)] = v
                    _fetched[p] = now
                    got += 1
            status.update(source="Open-Meteo", error=None)
        except Exception as exc:  # noqa: BLE001
            status.update(error=f"Open-Meteo: {exc}")
            log.info("open-meteo failed (%s); trying MET Norway", exc)
            for p in chunk[:40]:
                if _metno(p):
                    got += 1
    return got


def _metno(p: tuple) -> bool:
    try:
        r = httpx.get("https://api.met.no/weatherapi/locationforecast/2.0/compact", headers=UA, timeout=15,
                      params={"lat": p[0], "lon": p[1]})
        r.raise_for_status()
        series = r.json()["properties"]["timeseries"]
        times, rain, wind, temp = [], [], [], []
        for s in series:
            det = s["data"]["instant"]["details"]
            nxt = (s["data"].get("next_1_hours") or {}).get("details", {})
            times.append(s["time"])
            rain.append(nxt.get("precipitation_amount"))
            wind.append(det.get("wind_speed", 0) * 3.6 if det.get("wind_speed") is not None else None)
            temp.append(det.get("air_temperature"))
        with _lock:
            for d, v in _daily_from_hourly(times, rain, wind, temp).items():
                _cache[(p, d)] = v
            _fetched[p] = time.time()
        status.update(source="MET Norway")
        return True
    except Exception as exc:  # noqa: BLE001
        status.update(error=f"MET Norway: {exc}")
        return False


def get(lat: float, lon: float, day: date | str) -> tuple | None:
    d = day.isoformat() if isinstance(day, (date, datetime)) else str(day)[:10]
    return _cache.get((_key(lat, lon), d))
