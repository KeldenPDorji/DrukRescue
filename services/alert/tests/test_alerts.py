from datetime import UTC, datetime, timedelta

from conftest import ADMIN, CITIZEN

FLOOD_ALERT = {
    "title": "Flash flood warning",
    "message": "Move to higher ground near the Wang Chhu",
    "district": "Thimphu",
    "severity": "CRITICAL",
}


def issue(client, **overrides):
    res = client.post("/alerts", json={**FLOOD_ALERT, **overrides}, headers=ADMIN)
    assert res.status_code == 201, res.text
    return res.json()


def future(minutes=60):
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def test_issue_saves_and_publishes(client, bus):
    a = issue(client, expires_at=future())
    assert a["issued_by"] == "admin-1" and a["active"] is True
    [event] = bus.sent("alert.issued")
    assert event == {
        "alert_id": a["id"], "title": "Flash flood warning", "message": FLOOD_ALERT["message"],
        "district": "Thimphu", "severity": "CRITICAL", "issued_by": "admin-1", "expires_at": a["expires_at"],
    }


def test_notification_turns_event_into_alert(client, bus):
    """The payload has what services/notification/app/messages.py reads."""
    issue(client, district=None)
    event = bus.sent("alert.issued")[0]
    assert event["district"] is None and event["title"] and event["message"] and event["severity"]


def test_only_admin_can_write(client, bus):
    assert client.post("/alerts", json=FLOOD_ALERT, headers=CITIZEN).status_code == 403
    assert client.post("/alerts", json=FLOOD_ALERT).status_code == 401
    a = issue(client)
    assert client.post(f"/alerts/{a['id']}/cancel", headers=CITIZEN).status_code == 403
    assert len(bus.sent("alert.issued")) == 1


def test_validation(client):
    assert client.post("/alerts", json={**FLOOD_ALERT, "severity": "APOCALYPTIC"}, headers=ADMIN).status_code == 422
    assert client.post("/alerts", json={**FLOOD_ALERT, "title": ""}, headers=ADMIN).status_code == 422
    assert client.post("/alerts", json={**FLOOD_ALERT, "message": "x" * 1001}, headers=ADMIN).status_code == 422
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    assert client.post("/alerts", json={**FLOOD_ALERT, "expires_at": past}, headers=ADMIN).status_code == 422


def test_blank_district_means_nationwide(client):
    assert issue(client, district="  ")["district"] is None


def test_list_newest_first_and_district_includes_nationwide(client):
    first = issue(client, district="Paro")
    second = issue(client, district=None)
    third = issue(client, district="Thimphu")
    everything = client.get("/alerts", headers=CITIZEN).json()
    assert [a["id"] for a in everything] == [third["id"], second["id"], first["id"]]
    thimphu = client.get("/alerts", params={"district": "Thimphu"}, headers=CITIZEN).json()
    assert [a["id"] for a in thimphu] == [third["id"], second["id"]]


def test_active_filter_excludes_cancelled_and_expired(client):
    from app.main import database
    from app.models import Alert

    live = issue(client)
    cancelled = issue(client)
    expired = issue(client, expires_at=future())
    client.post(f"/alerts/{cancelled['id']}/cancel", headers=ADMIN)
    with database.session() as db:  # expire it without sleeping
        db.get(Alert, expired["id"]).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()

    active = client.get("/alerts", params={"active": "true"}, headers=CITIZEN).json()
    assert [a["id"] for a in active] == [live["id"]]
    inactive = client.get("/alerts", params={"active": "false"}, headers=CITIZEN).json()
    assert {a["id"] for a in inactive} == {cancelled["id"], expired["id"]}
    assert client.get(f"/alerts/{expired['id']}", headers=CITIZEN).json()["active"] is False


def test_get_one_and_404(client):
    a = issue(client)
    assert client.get(f"/alerts/{a['id']}", headers=CITIZEN).json()["title"] == "Flash flood warning"
    assert client.get("/alerts/999", headers=CITIZEN).status_code == 404
    assert client.post("/alerts/999/cancel", headers=ADMIN).status_code == 404


def test_cancel_publishes_once(client, bus):
    a = issue(client)
    res = client.post(f"/alerts/{a['id']}/cancel", headers=ADMIN)
    assert res.status_code == 200 and res.json()["active"] is False and res.json()["cancelled_at"]
    assert client.post(f"/alerts/{a['id']}/cancel", headers=ADMIN).status_code == 409
    assert bus.sent("alert.cancelled") == [{
        "alert_id": a["id"], "district": "Thimphu", "cancelled_by": "admin-1",
        "cancelled_at": res.json()["cancelled_at"],
    }]
