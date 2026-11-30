"""POST /dispatch/manual (TASKS.md C3): admin picks the responder + vehicle."""

from conftest import ADMIN, CITIZEN
from test_dispatch import seed

from app.main import bus

BODY = {"incident_id": "INC-2026-001", "responder_id": 1, "vehicle_id": 10}


def seed_incident(world, status="VERIFIED"):
    seed(world, incident_status=status)
    world.incidents["INC-2026-001"].update(type="FLOOD", severity="HIGH", lat=27.4447, lng=89.6476,
                                           district="Thimphu", location_name="Babesa", reporter_id="citizen-1",
                                           created_at="2026-10-21T00:00:00+00:00")


def test_manual_dispatch_claims_chosen_units_and_publishes(world, client):
    seed_incident(world)
    res = client.post("/dispatch/manual", json=BODY, headers=ADMIN)
    assert res.status_code == 200, res.text
    # The admin's choice wins even though responder 2 is nearer and RESCUE is preferred for floods.
    assert world.responders[1]["status"] == "BUSY" and world.responders[1]["current_incident_id"] == "INC-2026-001"
    assert world.vehicles[10]["status"] == "BUSY"
    assert world.responders[2]["status"] == "AVAILABLE"
    event = bus.sent("dispatch.assigned")[0]
    assert event == res.json()
    assert event["responder_id"] == 1 and event["vehicle_id"] == 10 and event["manual"] is True
    assert event["incident_type"] == "FLOOD" and event["reporter_id"] == "citizen-1"
    assert event["distance_km"] is not None and event["time_to_dispatch_seconds"] > 0


def test_responder_taken_is_409_and_nothing_claimed(world, client):
    seed_incident(world)
    world.responders[1]["status"] = "BUSY"
    res = client.post("/dispatch/manual", json=BODY, headers=ADMIN)
    assert res.status_code == 409
    assert world.vehicles[10]["status"] == "AVAILABLE"
    assert bus.sent("dispatch.assigned") == []


def test_vehicle_taken_is_409_and_responder_released(world, client):
    seed_incident(world)
    world.vehicles[10]["status"] = "BUSY"
    res = client.post("/dispatch/manual", json=BODY, headers=ADMIN)
    assert res.status_code == 409
    assert world.responders[1]["status"] == "AVAILABLE" and world.responders[1]["current_incident_id"] is None
    assert bus.sent("dispatch.assigned") == []


def test_incident_must_be_verified(world, client):
    seed_incident(world, status="DISPATCHED")
    assert client.post("/dispatch/manual", json=BODY, headers=ADMIN).status_code == 409
    assert world.responders[1]["status"] == "AVAILABLE"


def test_unknown_incident_or_unit_is_404(world, client):
    seed_incident(world)
    assert client.post("/dispatch/manual", json={**BODY, "incident_id": "INC-404"}, headers=ADMIN).status_code == 404
    assert client.post("/dispatch/manual", json={**BODY, "responder_id": 99}, headers=ADMIN).status_code == 404
    res = client.post("/dispatch/manual", json={**BODY, "vehicle_id": 99}, headers=ADMIN)
    assert res.status_code == 404
    assert world.responders[1]["status"] == "AVAILABLE"  # released again


def test_location_outage_does_not_block_manual_dispatch(world, client):
    seed_incident(world)
    world.fail_service = "location"  # distance/ETA are optional for a manual pick
    res = client.post("/dispatch/manual", json=BODY, headers=ADMIN)
    assert res.status_code == 200
    assert res.json()["distance_km"] is None and world.vehicles[10]["status"] == "BUSY"


def test_dependency_outage_is_503_and_units_released(world, client):
    seed_incident(world)
    world.fail_service = "vehicle"
    assert client.post("/dispatch/manual", json=BODY, headers=ADMIN).status_code == 503
    assert world.responders[1]["status"] == "AVAILABLE"


def test_admin_only_and_validated(world, client):
    seed_incident(world)
    assert client.post("/dispatch/manual", json=BODY, headers=CITIZEN).status_code == 403
    assert client.post("/dispatch/manual", json={"incident_id": "INC-2026-001"}, headers=ADMIN).status_code == 422
    assert client.post("/dispatch/manual", json={**BODY, "responder_id": 0}, headers=ADMIN).status_code == 422
