import subprocess
import sys

import pytest
from conftest import ADMIN, CITIZEN, FLOOD, OTHER_CITIZEN, RESPONDER

from app.lifecycle import IncidentType, Severity, Status, can_transition


def report(client, headers=CITIZEN, **overrides):
    res = client.post("/incidents", json={**FLOOD, **overrides}, headers=headers)
    assert res.status_code == 201, res.text
    return res.json()


def assigned_event(incident_id, **kw):
    return {
        "incident_id": incident_id, "responder_id": 4, "responder_user_id": "resp-user-1",
        "responder_name": "Karma", "team": "Rescue Team 04", "vehicle_id": 7,
        "vehicle_name": "BP-1-A1234", "eta_minutes": 8.5, **kw,
    }


@pytest.mark.parametrize(
    ("current", "target", "ok"),
    [
        (Status.REPORTED, Status.VERIFIED, True),
        (Status.REPORTED, Status.DISPATCHED, False),
        (Status.VERIFIED, Status.DISPATCHED, True),
        (Status.DISPATCHED, Status.IN_PROGRESS, True),
        (Status.IN_PROGRESS, Status.RESOLVED, True),
        (Status.RESOLVED, Status.CANCELLED, False),
        (Status.IN_PROGRESS, Status.CANCELLED, False),
        (Status.DISPATCHED, Status.VERIFIED, True),  # responder rejected
        (Status.IN_PROGRESS, Status.VERIFIED, False),
    ],
)
def test_lifecycle_rules(current, target, ok):
    assert can_transition(current, target) is ok


def test_report_creates_incident_and_publishes_event(client, bus):
    inc = report(client)
    assert inc["id"].startswith("INC-") and inc["id"].endswith("-001")
    assert inc["status"] == "REPORTED"
    assert bus.sent("incident.created")[0]["id"] == inc["id"]
    assert bus.sent("dispatch.requests") == []  # nothing goes to Dispatch until verified


def test_validation(client):
    assert client.post("/incidents", json={**FLOOD, "type": "ALIENS"}, headers=CITIZEN).status_code == 422
    assert client.post("/incidents", json={**FLOOD, "photo_url": "javascript:alert(1)"}, headers=CITIZEN).status_code == 422
    assert client.post("/incidents", json=FLOOD).status_code == 401


def test_citizens_only_see_their_own(client):
    mine = report(client)
    report(client, headers=OTHER_CITIZEN)
    assert [i["id"] for i in client.get("/incidents", headers=CITIZEN).json()] == [mine["id"]]
    assert len(client.get("/incidents", headers=ADMIN).json()) == 2
    assert client.get(f"/incidents/{mine['id']}", headers=OTHER_CITIZEN).status_code == 404


def test_full_lifecycle(client, bus):
    inc = report(client)
    code = inc["id"]

    # only admins verify
    assert client.post(f"/incidents/{code}/verify", headers=CITIZEN).status_code == 403
    verified = client.post(f"/incidents/{code}/verify", headers=ADMIN).json()
    assert verified["status"] == "VERIFIED"
    request = bus.sent("dispatch.requests")[0]
    assert request["incident_id"] == code and request["attempt"] == 1

    # Dispatch assigns a team
    bus.deliver("dispatch.assigned", assigned_event(code))
    dispatched = client.get(f"/incidents/{code}", headers=CITIZEN).json()
    assert dispatched["status"] == "DISPATCHED"
    assert dispatched["assigned_team"] == "Rescue Team 04"

    # duplicate delivery is harmless
    bus.deliver("dispatch.assigned", assigned_event(code))
    assert bus.sent("dispatch.release_requested") == []

    # the responder now sees it and moves it along
    assert [i["id"] for i in client.get("/incidents", headers=RESPONDER).json()] == [code]
    assert client.post(f"/incidents/{code}/progress", json={"stage": "RESOLVED"}, headers=RESPONDER).status_code == 409
    for stage, expected in [("EN_ROUTE", "DISPATCHED"), ("ON_SCENE", "IN_PROGRESS"), ("RESOLVED", "RESOLVED")]:
        res = client.post(f"/incidents/{code}/progress", json={"stage": stage}, headers=RESPONDER)
        assert res.status_code == 200, res.text
        assert res.json()["status"] == expected

    stages = [t["stage"] for t in client.get(f"/incidents/{code}/timeline", headers=CITIZEN).json()]
    assert stages[-3:] == ["EN_ROUTE", "ON_SCENE", "RESOLVED"]
    final = bus.sent("incident.status_changed")[-1]
    assert final["status"] == "RESOLVED" and final["assigned_responder_id"] == 4  # Dispatch uses this to free units


def test_other_responders_cannot_update_progress(client, bus):
    code = report(client)["id"]
    client.post(f"/incidents/{code}/verify", headers=ADMIN)
    bus.deliver("dispatch.assigned", assigned_event(code))
    stranger = {"X-User-Id": "resp-user-9", "X-User-Role": "RESPONDER"}
    assert client.post(f"/incidents/{code}/progress", json={"stage": "EN_ROUTE"}, headers=stranger).status_code == 403


def test_assignment_after_cancel_releases_units(client, bus):
    code = report(client)["id"]
    client.post(f"/incidents/{code}/verify", headers=ADMIN)
    client.post(f"/incidents/{code}/cancel", json={"reason": "false alarm"}, headers=ADMIN)
    bus.deliver("dispatch.assigned", assigned_event(code))
    assert client.get(f"/incidents/{code}", headers=ADMIN).json()["status"] == "CANCELLED"
    release = bus.sent("dispatch.release_requested")[0]
    assert release["assigned_responder_id"] == 4 and release["assigned_vehicle_id"] == 7


def test_reporter_can_cancel_only_before_verification(client):
    first = report(client)["id"]
    assert client.post(f"/incidents/{first}/cancel", json={}, headers=CITIZEN).json()["status"] == "CANCELLED"
    second = report(client)["id"]
    client.post(f"/incidents/{second}/verify", headers=ADMIN)
    assert client.post(f"/incidents/{second}/cancel", json={}, headers=CITIZEN).status_code == 403


def test_unassigned_is_recorded_and_redispatch_requeues(client, bus):
    code = report(client)["id"]
    client.post(f"/incidents/{code}/verify", headers=ADMIN)
    bus.deliver("dispatch.unassigned", {"incident_id": code, "reason": "No responder available"})
    assert client.get(f"/incidents/{code}/timeline", headers=ADMIN).json()[-1]["stage"] == "AWAITING_UNITS"
    assert client.post(f"/incidents/{code}/redispatch", headers=ADMIN).status_code == 200
    assert len(bus.sent("dispatch.requests")) == 2


def test_auto_verify(client, bus, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "AUTO_VERIFY", True)
    assert report(client)["status"] == "VERIFIED"
    assert len(bus.sent("dispatch.requests")) == 1


def test_every_type_and_severity_is_exported_before_the_first_report():
    # In a fresh process: the counters are global, so other tests' reports would hide a missing one.
    script = "import app.main; from prometheus_client import generate_latest as g; print(g().decode())"
    out = subprocess.run([sys.executable, "-W", "ignore", "-c", script], capture_output=True, text=True, timeout=60).stdout  # noqa: S603
    lines = [line for line in out.splitlines() if line.startswith("drukrescue_incidents_created_total{")]
    assert len(lines) == len(IncidentType) * len(Severity)
    assert all(line.endswith(" 0.0") for line in lines)


def test_active_metric(client):
    report(client)
    assert 'drukrescue_incidents_active{severity="HIGH"} 1.0' in client.get("/metrics").text
    assert 'drukrescue_incidents_created_total{severity="HIGH",type="FLOOD"}' in client.get("/metrics").text


# --- B4: responder rejects an assignment ---------------------------------------------------
def dispatched(client, bus, **kw):
    code = report(client)["id"]
    client.post(f"/incidents/{code}/verify", headers=ADMIN)
    bus.deliver("dispatch.assigned", assigned_event(code, **kw))
    return code


def test_reject_requeues_without_that_responder(client, bus):
    code = dispatched(client, bus)
    res = client.post(f"/incidents/{code}/reject", json={"reason": "vehicle broke down"}, headers=RESPONDER)
    assert res.status_code == 200, res.text
    inc = res.json()
    assert inc["status"] == "VERIFIED"
    assert inc["assigned_responder_id"] is None and inc["assigned_vehicle_id"] is None and inc["dispatched_at"] is None

    assert bus.sent("dispatch.release_requested") == [{
        "incident_id": code, "assigned_responder_id": 4, "assigned_vehicle_id": 7, "reason": "rejected by responder",
    }]
    first, requeued = bus.sent("dispatch.requests")
    assert first["excluded_responder_ids"] == []
    assert requeued["incident_id"] == code and requeued["excluded_responder_ids"] == [4]
    changed = bus.sent("incident.status_changed")[-1]
    assert changed["from_status"] == "DISPATCHED" and changed["status"] == "VERIFIED"

    last = client.get(f"/incidents/{code}/timeline", headers=ADMIN).json()[-1]
    assert last["stage"] == "REJECTED" and "vehicle broke down" in last["note"]
    # the rejecting responder no longer sees it in their list
    assert client.get("/incidents", headers=RESPONDER).json() == []


def test_rejections_accumulate_and_survive_redispatch(client, bus):
    code = dispatched(client, bus)
    client.post(f"/incidents/{code}/reject", json={}, headers=RESPONDER)
    second = {"X-User-Id": "resp-user-2", "X-User-Role": "RESPONDER"}
    bus.deliver("dispatch.assigned", assigned_event(code, responder_id=5, responder_user_id="resp-user-2"))
    assert client.post(f"/incidents/{code}/reject", json={}, headers=second).status_code == 200
    assert bus.sent("dispatch.requests")[-1]["excluded_responder_ids"] == [4, 5]
    client.post(f"/incidents/{code}/redispatch", headers=ADMIN)
    assert bus.sent("dispatch.requests")[-1]["excluded_responder_ids"] == [4, 5]


def test_late_duplicate_of_rejected_assignment_is_released(client, bus):
    code = dispatched(client, bus)
    client.post(f"/incidents/{code}/reject", json={}, headers=RESPONDER)
    bus.deliver("dispatch.assigned", assigned_event(code))  # at-least-once redelivery of the old assignment
    inc = client.get(f"/incidents/{code}", headers=ADMIN).json()
    assert inc["status"] == "VERIFIED" and inc["assigned_responder_id"] is None
    assert len(bus.sent("dispatch.release_requested")) == 2

    # a different responder can still be assigned
    bus.deliver("dispatch.assigned", assigned_event(code, responder_id=5, responder_user_id="resp-user-2"))
    assert client.get(f"/incidents/{code}", headers=ADMIN).json()["status"] == "DISPATCHED"


def test_only_the_assigned_responder_can_reject(client, bus):
    code = dispatched(client, bus)
    stranger = {"X-User-Id": "resp-user-9", "X-User-Role": "RESPONDER"}
    assert client.post(f"/incidents/{code}/reject", json={}, headers=stranger).status_code == 403
    assert client.post(f"/incidents/{code}/reject", json={}, headers=CITIZEN).status_code == 403
    assert client.post(f"/incidents/{code}/reject", json={}, headers=ADMIN).status_code == 403
    assert client.post(f"/incidents/{code}/reject", json={"reason": "x" * 501}, headers=RESPONDER).status_code == 422
    assert client.post("/incidents/INC-1999-999/reject", json={}, headers=RESPONDER).status_code == 404
    assert bus.sent("dispatch.release_requested") == []


def test_cannot_reject_once_on_scene(client, bus):
    code = dispatched(client, bus)
    client.post(f"/incidents/{code}/progress", json={"stage": "ACCEPTED"}, headers=RESPONDER)
    client.post(f"/incidents/{code}/progress", json={"stage": "ON_SCENE"}, headers=RESPONDER)
    res = client.post(f"/incidents/{code}/reject", json={}, headers=RESPONDER)
    assert res.status_code == 409
    assert client.get(f"/incidents/{code}", headers=ADMIN).json()["status"] == "IN_PROGRESS"
