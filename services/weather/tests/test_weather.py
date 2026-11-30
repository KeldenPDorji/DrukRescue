import httpx
import pytest
from conftest import CITIZEN, OPEN_METEO

from app.districts import DISTRICTS, normalise


def get(client, district="thimphu"):
    return client.get(f"/weather/{district}", headers=CITIZEN)


def test_all_20_dzongkhags_are_inside_bhutan():
    assert len(DISTRICTS) == 20
    assert len(set(DISTRICTS.values())) == 20
    for name, (lat, lng) in DISTRICTS.items():
        assert name == normalise(name)
        assert 26.7 <= lat <= 28.3 and 88.7 <= lng <= 92.2, name


def test_list_districts(client):
    names = client.get("/weather", headers=CITIZEN).json()
    assert len(names) == 20 and names == sorted(names)


def test_fetches_from_open_meteo(client, open_meteo):
    body = get(client).json()
    assert body["district"] == "thimphu" and body["cached"] is False and body["fetched_at"]
    assert body["current"] == {
        "temperature_c": 8.3, "precipitation_mm": 1.5, "rain_mm": 1.2, "wind_speed_kmh": 0.6, "weather_code": 61,
        "precipitation_today_mm": 12.4, "observed_at": "2026-11-30T18:00+06:00",
    }
    params = open_meteo.requests[0].url.params
    assert open_meteo.requests[0].url.path == "/v1/forecast"
    assert (float(params["latitude"]), float(params["longitude"])) == DISTRICTS["thimphu"]


def test_second_request_is_served_from_cache(client, open_meteo, cache):
    first, second = get(client).json(), get(client).json()
    assert len(open_meteo.requests) == 1
    assert second == {**first, "cached": True}
    assert cache.ttl == {"weather:thimphu": 600, "weather:last:thimphu": 6 * 3600}


def test_each_district_is_cached_separately(client, open_meteo, cache):
    get(client, "thimphu")
    assert get(client, "paro").json()["district"] == "paro"
    assert len(open_meteo.requests) == 2
    assert get(client, "paro").json()["cached"] is True
    assert get(client, "thimphu").json()["district"] == "thimphu"
    assert set(cache.data) == {"weather:thimphu", "weather:paro", "weather:last:thimphu", "weather:last:paro"}


@pytest.mark.parametrize("name", ["Wangdue Phodrang", "wangdue-phodrang", "WANGDUE_PHODRANG", "wangdue%20phodrang"])
def test_district_name_spellings(client, name):
    assert get(client, name).json()["district"] == "wangdue phodrang"


def test_unknown_district_never_reaches_open_meteo(client, open_meteo):
    assert get(client, "atlantis").status_code == 404
    assert open_meteo.requests == []


def test_redis_down_still_answers(client, open_meteo, cache):
    cache.down = True
    for _ in range(2):
        res = get(client)
        assert res.status_code == 200 and res.json()["cached"] is False
    assert len(open_meteo.requests) == 2
    assert client.get("/readyz").status_code == 200  # Redis is optional, so the pod stays Ready


def test_no_redis_configured(client, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "cache", None)
    assert get(client).json()["cached"] is False


def test_corrupt_cache_entry_is_ignored(client, cache):
    cache.data["weather:thimphu"] = "{not json"
    res = get(client)
    assert res.status_code == 200 and res.json()["cached"] is False


def _timeout():
    raise httpx.ConnectTimeout("too slow")


@pytest.mark.parametrize("response", [
    _timeout,
    lambda: httpx.Response(500, json=OPEN_METEO),  # an error status is an error, whatever the body says
    lambda: httpx.Response(429, json={"reason": "rate limited"}),
    lambda: httpx.Response(200, text="<html>not json</html>"),
    lambda: httpx.Response(200, json={}),
    lambda: httpx.Response(200, json=[]),
    lambda: httpx.Response(200, json={**OPEN_METEO, "daily": {"precipitation_sum": []}}),
    lambda: httpx.Response(200, json={**OPEN_METEO, "current": None}),
], ids=["timeout", "500", "429", "html", "empty", "list", "no-daily", "null-current"])
def test_open_meteo_failure_is_502_and_not_cached(client, open_meteo, cache, response):
    open_meteo.response = response
    res = get(client)
    assert res.status_code == 502
    assert "open-meteo" not in res.text.lower()  # no upstream details leak to the caller
    assert cache.data == {}


def test_last_good_answer_is_served_as_stale_when_the_cache_has_expired(client, open_meteo, cache):
    first = get(client).json()
    del cache.data["weather:thimphu"]  # its 10 minutes are over
    open_meteo.response = _timeout
    assert get(client).json() == {**first, "cached": True, "stale": True}
    assert get(client, "paro").status_code == 502  # another district's reading is never used

    open_meteo.response = lambda: httpx.Response(200, json=OPEN_METEO)
    assert get(client).json()["stale"] is False  # recovers by itself


def test_stale_fallback_with_redis_down_is_502(client, open_meteo, cache):
    get(client)
    cache.down = True
    open_meteo.response = _timeout
    assert get(client).status_code == 502


def test_cached_answer_survives_an_open_meteo_outage(client, open_meteo):
    get(client)
    open_meteo.response = lambda: httpx.Response(503)
    res = get(client)
    assert res.status_code == 200 and res.json()["cached"] is True


def test_needs_identity(client):
    assert client.get("/weather/thimphu").status_code == 401
    assert client.get("/weather").status_code == 401


def test_lookup_metric(client):
    get(client)
    get(client)
    text = client.get("/metrics").text
    assert 'drukrescue_weather_lookups_total{result="cache"}' in text
    assert 'drukrescue_weather_lookups_total{result="upstream"}' in text
