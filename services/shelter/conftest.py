import os

os.environ.update({"SERVICE_NAME": "shelter", "EVENTS_BACKEND": "memory", "DATABASE_URL": "sqlite://"})

import httpx
import pytest
from fastapi.testclient import TestClient

ADMIN = {"X-User-Id": "admin-1", "X-User-Role": "ADMIN"}
CITIZEN = {"X-User-Id": "citizen-1", "X-User-Role": "CITIZEN"}


class FakeLocation:
    """Stands in for the Location service: ranks units by straight-line distance (like the real one)."""

    def __init__(self):
        self.down = False
        self.requests: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        import json
        import math

        if self.down:
            raise httpx.ConnectError("location is down")
        body = json.loads(request.content)
        self.requests.append(body)
        o = body["origin"]
        ranked = []
        for u in body["units"]:
            km = math.dist((o["lat"], o["lng"]), (u["lat"], u["lng"])) * 111  # close enough for tests
            ranked.append({**u, "distance_km": round(km, 3)})
        ranked.sort(key=lambda u: u["distance_km"])
        return httpx.Response(200, json={"origin": o, "results": ranked[: body.get("limit") or None]})


@pytest.fixture
def location(monkeypatch):
    from app import main

    fake = FakeLocation()
    monkeypatch.setitem(main._clients, "location",
                        httpx.Client(base_url="http://location", transport=httpx.MockTransport(fake.handler)))
    return fake


@pytest.fixture
def client(location):
    from app.main import app, database
    from app.models import Base

    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(database.engine)
