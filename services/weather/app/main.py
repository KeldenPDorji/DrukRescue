"""Weather service: current conditions per district, from Open-Meteo (free, no API key), cached in Redis.

GET /weather/{district}:
  1. unknown district                     -> 404 (the caller never controls the upstream URL)
  2. cached in Redis (weather:<district>)  -> answer from the cache
  3. otherwise call Open-Meteo, cache the answer for WEATHER_CACHE_SECONDS, return it
  4. Open-Meteo failed                     -> the last good answer (weather:last:<district>) marked "stale": true
  5. ... and there is none                 -> 502

Why 4: Open-Meteo is far away (about 300 ms) and sometimes stalls for a minute. In an emergency an hour-old reading,
clearly labelled, beats an error page.

Redis is only an optimisation: if it is down we answer uncached, so it is not a readiness check.
"""

from __future__ import annotations

import json
import logging

import httpx
import redis
from fastapi import APIRouter, Depends, HTTPException, status
from prometheus_client import Counter

from app.districts import DISTRICTS, normalise
from drukcommon import Principal, create_app, get_principal, get_settings
from drukcommon.config import env_int, env_str
from drukcommon.timeutil import iso, utcnow

log = logging.getLogger("weather")

CACHE_SECONDS = env_int("WEATHER_CACHE_SECONDS", 600)
STALE_SECONDS = env_int("WEATHER_STALE_SECONDS", 6 * 3600)  # how long the last good answer may stand in
OPEN_METEO_URL = env_str("OPEN_METEO_URL", "https://api.open-meteo.com")

REQUESTS = Counter("drukrescue_weather_lookups_total", "Weather lookups by where the answer came from", ["result"])

upstream = httpx.Client(base_url=OPEN_METEO_URL, timeout=5)


def _connect_redis() -> redis.Redis | None:
    url = get_settings().redis_url
    if not url:
        log.warning("no REDIS_URL / REDIS_HOST configured, answers will not be cached")
        return None
    # Short timeouts: a slow cache must not be slower than the API it protects.
    return redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True)


cache = _connect_redis()


# --- cache ----------------------------------------------------------------------------------
def _read(key: str) -> dict | None:
    if cache is None:
        return None
    try:
        raw = cache.get(key)
        return json.loads(raw) if raw else None
    except (redis.RedisError, ValueError):
        log.warning("weather cache unavailable, answering uncached", exc_info=True)
        return None


def cache_get(district: str) -> dict | None:
    return _read(f"weather:{district}")


def last_good(district: str) -> dict | None:
    return _read(f"weather:last:{district}")


def cache_set(district: str, value: dict) -> None:
    if cache is None or CACHE_SECONDS <= 0:
        return
    raw = json.dumps(value)
    try:
        cache.set(f"weather:{district}", raw, ex=CACHE_SECONDS)
        cache.set(f"weather:last:{district}", raw, ex=max(STALE_SECONDS, CACHE_SECONDS))
    except redis.RedisError:
        log.warning("could not cache weather", exc_info=True)


# --- Open-Meteo -----------------------------------------------------------------------------
def fetch(district: str) -> dict:
    lat, lng = DISTRICTS[district]
    res = upstream.get("/v1/forecast", params={
        "latitude": lat, "longitude": lng,
        "current": "temperature_2m,precipitation,rain,wind_speed_10m,weather_code",
        "daily": "precipitation_sum", "timezone": "Asia/Thimphu", "forecast_days": 1,
    })
    res.raise_for_status()
    body = res.json()
    now = body["current"]
    return {
        "district": district,
        "current": {
            "temperature_c": now["temperature_2m"],
            "precipitation_mm": now["precipitation"],
            "rain_mm": now["rain"],
            "wind_speed_kmh": now["wind_speed_10m"],
            "weather_code": now["weather_code"],  # WMO code, e.g. 61 = rain, 95 = thunderstorm
            "precipitation_today_mm": body["daily"]["precipitation_sum"][0],
            "observed_at": f"{now['time']}+06:00",  # Open-Meteo returns local (Asia/Thimphu) time without an offset
        },
        "fetched_at": iso(utcnow()),
    }


# --- routes ---------------------------------------------------------------------------------
router = APIRouter(prefix="/weather", tags=["weather"])


@router.get("")
def list_districts(_: Principal = Depends(get_principal)):
    return sorted(DISTRICTS)


@router.get("/{district}")
def weather_for(district: str, _: Principal = Depends(get_principal)):
    district = normalise(district)
    if district not in DISTRICTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown district (GET /weather lists them)")

    if hit := cache_get(district):
        REQUESTS.labels("cache").inc()
        return {**hit, "cached": True, "stale": False}

    try:
        fresh = fetch(district)
    except (httpx.HTTPError, ValueError, LookupError, TypeError):  # unreachable, error status or unexpected body
        log.exception("Open-Meteo lookup failed", extra={"district": district})
        if old := last_good(district):
            REQUESTS.labels("stale").inc()
            return {**old, "cached": True, "stale": True}  # fetched_at says how old it is
        REQUESTS.labels("error").inc()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Weather provider unavailable, try again later") from None
    REQUESTS.labels("upstream").inc()
    cache_set(district, fresh)
    return {**fresh, "cached": False, "stale": False}


def _close() -> None:
    upstream.close()
    if cache is not None:
        cache.close()


app = create_app(service="weather", title="DrukRescue Weather", on_shutdown=[_close])
app.include_router(router)
