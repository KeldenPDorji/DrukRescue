import os

os.environ.update({"SERVICE_NAME": "weather", "EVENTS_BACKEND": "memory"})

import httpx
import pytest
import redis
from fastapi.testclient import TestClient

CITIZEN = {"X-User-Id": "citizen-1", "X-User-Role": "CITIZEN"}

# A real Open-Meteo answer for Thimphu (trimmed).
OPEN_METEO = {
    "latitude": 27.521967, "longitude": 89.69765, "timezone": "Asia/Thimphu",
    "current": {"time": "2026-11-30T18:00", "interval": 900, "temperature_2m": 8.3, "precipitation": 1.5,
                "rain": 1.2, "wind_speed_10m": 0.6, "weather_code": 61},
    "daily": {"time": ["2026-11-30"], "precipitation_sum": [12.4]},
}


class FakeOpenMeteo:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.response = lambda: httpx.Response(200, json=OPEN_METEO)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.response()


class FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.down = False

    def _check(self):
        if self.down:
            raise redis.ConnectionError("down")

    def get(self, key):
        self._check()
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self._check()
        self.data[key], self.ttl[key] = value, ex

    def close(self):
        pass


@pytest.fixture
def open_meteo(monkeypatch):
    import app.main as main

    fake = FakeOpenMeteo()
    monkeypatch.setattr(main, "upstream", httpx.Client(base_url="https://open-meteo.test",
                                                       transport=httpx.MockTransport(fake.handler)))
    return fake


@pytest.fixture
def cache(monkeypatch):
    import app.main as main

    fake = FakeRedis()
    monkeypatch.setattr(main, "cache", fake)
    return fake


@pytest.fixture
def client(open_meteo, cache):
    from app.main import app

    with TestClient(app) as c:
        yield c
