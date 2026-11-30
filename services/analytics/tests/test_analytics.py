import itertools

import pytest
from conftest import ADMIN, CITIZEN

from app.main import percentile


def at(minute: int, second: int = 0) -> str:
    return f"2026-11-30T10:{minute:02d}:{second:02d}+00:00"


def snapshot(status="REPORTED", minute=0, code="INC-2026-001", **kw) -> dict:
    """An incident as carried by incident.created / incident.status_changed (docs/events.md)."""
    return {"id": code, "type": "FLOOD", "severity": "HIGH", "status": status, "district": "Thimphu",
            "created_at": at(0), "updated_at": at(minute), "resolved_at": None, **kw}


def assigned(minute=2, seconds=120.0, code="INC-2026-001", **kw) -> dict:
    return {"incident_id": code, "incident_type": "FLOOD", "severity": "HIGH", "district": "Thimphu",
            "assigned_at": at(minute), "time_to_dispatch_seconds": seconds, **kw}


# One incident's life, as (event type, payload) in the order it really happens.
LIFE = [
    ("incident.created", snapshot("REPORTED", 0)),
    ("incident.status_changed", snapshot("VERIFIED", 1)),
    ("dispatch.assigned", assigned(2, 120.0)),
    ("incident.status_changed", snapshot("DISPATCHED", 3)),
    ("incident.status_changed", snapshot("RESOLVED", 9, resolved_at=at(9))),
]


def deliver(bus, *events):
    for event_type, data in events:
        assert bus.deliver(event_type, data) == 1


def stats(client, **params):
    res = client.get("/analytics/stats", params=params, headers=ADMIN)
    assert res.status_code == 200, res.text
    return res.json()


def fact(code="INC-2026-001"):
    from app.main import database
    from app.models import IncidentFact
    from drukcommon.timeutil import iso

    with database.session() as db:
        f = db.get(IncidentFact, code)
        return f and {"type": f.type, "severity": f.severity, "district": f.district, "status": f.status,
                      "reported_at": iso(f.reported_at), "dispatched_at": iso(f.dispatched_at),
                      "seconds": f.time_to_dispatch_seconds, "resolved_at": iso(f.resolved_at)}


FINAL = {"type": "FLOOD", "severity": "HIGH", "district": "Thimphu", "status": "RESOLVED", "reported_at": at(0),
         "dispatched_at": at(2), "seconds": 120.0, "resolved_at": at(9)}


def test_empty(client):
    assert stats(client) == {"total": 0, "by_type": {}, "by_status": {}, "by_district": {},
                             "avg_time_to_dispatch_seconds": None, "p95_time_to_dispatch_seconds": None}


def test_one_incident_from_report_to_resolved(client, bus):
    expected = ["REPORTED", "VERIFIED", "VERIFIED", "DISPATCHED", "RESOLVED"]
    for event, status in zip(LIFE, expected, strict=True):
        deliver(bus, event)
        assert fact()["status"] == status
    assert fact() == FINAL


def test_same_event_twice_changes_nothing(client, bus):
    for event in LIFE:
        deliver(bus, event)
        once = fact()
        deliver(bus, event)
        assert fact() == once
    assert stats(client)["total"] == 1


@pytest.mark.parametrize("order", list(itertools.permutations(range(len(LIFE)))))
def test_any_delivery_order_gives_the_same_result(client, bus, order):
    """All 120 orders the five events could arrive in."""
    deliver(bus, *(LIFE[i] for i in order))
    assert fact() == FINAL


def test_old_event_redelivered_at_the_end_does_not_rewind(client, bus):
    deliver(bus, *LIFE, LIFE[0], LIFE[1], LIFE[2])
    assert fact() == FINAL


def test_assignment_before_created_is_already_countable(client, bus):
    deliver(bus, LIFE[2])
    assert fact()["reported_at"] == at(0)  # assigned_at - time_to_dispatch
    assert stats(client)["by_status"] == {"DISPATCHED": 1}


def test_rejected_job_counts_the_latest_assignment(client, bus):
    second = ("dispatch.assigned", assigned(6, 360.0))
    rejected = ("incident.status_changed", snapshot("VERIFIED", 4, from_status="DISPATCHED", stage="REJECTED"))
    deliver(bus, *LIFE[:4], rejected, second)
    assert fact()["status"] == "VERIFIED"
    assert fact()["dispatched_at"] == at(6) and fact()["seconds"] == 360.0
    deliver(bus, LIFE[2])  # the first assignment, redelivered late
    assert fact()["seconds"] == 360.0


def test_cancelled_sets_resolved_at(client, bus):
    deliver(bus, LIFE[0], ("incident.status_changed", snapshot("CANCELLED", 5, resolved_at=at(5))))
    assert fact()["status"] == "CANCELLED" and fact()["resolved_at"] == at(5)


def test_resolved_at_never_moves_backwards(client, bus):
    deliver(bus, *LIFE, ("incident.status_changed", snapshot("RESOLVED", 7, resolved_at=at(7))))
    assert fact()["resolved_at"] == at(9)


def test_events_without_an_incident_id_are_ignored(client, bus):
    deliver(bus, ("incident.created", {"type": "FLOOD"}), ("dispatch.assigned", {"id": "not-the-right-key"}))
    assert stats(client)["total"] == 0


def test_stats_shape_and_numbers(client, bus):
    for n, (kind, district, seconds) in enumerate([
        ("FLOOD", "Thimphu", 10.0), ("FLOOD", "Thimphu", 20.0), ("FIRE", "Paro", 30.0), ("FIRE", None, None),
    ]):
        code = f"INC-2026-{n:03d}"
        deliver(bus, ("incident.created", snapshot(code=code, type=kind, district=district)))
        if seconds is not None:
            deliver(bus, ("dispatch.assigned", assigned(seconds=seconds, code=code)),
                    ("incident.status_changed", snapshot("DISPATCHED", 3, code=code, type=kind, district=district)))
    assert stats(client) == {
        "total": 4,
        "by_type": {"FLOOD": 2, "FIRE": 2},
        "by_status": {"DISPATCHED": 3, "REPORTED": 1},
        "by_district": {"Thimphu": 2, "Paro": 1, "UNKNOWN": 1},
        "avg_time_to_dispatch_seconds": 20.0,
        "p95_time_to_dispatch_seconds": 29.0,
    }


def test_since_filters_by_report_time(client, bus):
    deliver(bus, ("incident.created", snapshot(code="OLD", created_at="2026-11-29T10:00:00+00:00")),
            ("incident.created", snapshot(code="NEW", created_at=at(0))),
            ("dispatch.assigned", assigned(code="OLD", seconds=999.0)),
            ("dispatch.assigned", assigned(code="NEW", seconds=5.0)))
    recent = stats(client, since="2026-11-30T00:00:00Z")
    assert recent["total"] == 1 and recent["avg_time_to_dispatch_seconds"] == 5.0
    assert stats(client, since="2026-11-30T00:00:00.000Z")["total"] == 1  # what the browser's toISOString() sends
    assert stats(client, since=at(0))["total"] == 1  # inclusive
    # The report was at 10:00 UTC = 16:00 in Bhutan, so the offset must be honoured in both directions.
    assert stats(client, since="2026-11-30T15:30:00+06:00")["total"] == 1
    assert stats(client, since="2026-11-30T16:30:00+06:00")["total"] == 0
    assert stats(client)["total"] == 2
    assert client.get("/analytics/stats", params={"since": "yesterday"}, headers=ADMIN).status_code == 422


def test_admin_only(client):
    assert client.get("/analytics/stats", headers=CITIZEN).status_code == 403
    assert client.get("/analytics/stats").status_code == 401


@pytest.mark.parametrize(("values", "expected"), [
    ([], None), ([7.0], 7.0), ([0.0, 100.0], 95.0), ([float(n) for n in range(101)], 95.0),
])
def test_percentile(values, expected):
    assert percentile(values, 0.95) == expected


def test_losing_an_insert_race_merges_into_the_winners_row(client, bus, monkeypatch, tmp_path):
    """Two pods get the first two events of one incident at once: both see no row, one INSERT loses.

    Uses a file database so the two "pods" really have separate connections.
    """
    import app.main as main
    from app.models import Base, IncidentFact
    from drukcommon import Database

    url = f"sqlite:///{tmp_path}/race.db"
    monkeypatch.setattr(main, "database", Database(url))
    other_pod = Database(url)
    Base.metadata.create_all(other_pod.engine)

    real, calls = main.apply_assignment, []

    def other_pod_commits_first(fact, event):
        calls.append(fact)
        if len(calls) == 1:
            with other_pod.session() as db:
                db.add(IncidentFact(incident_id=fact.incident_id, type="FLOOD", status="REPORTED"))
                db.commit()
        real(fact, event)

    monkeypatch.setattr(main, "apply_assignment", other_pod_commits_first)
    deliver(bus, LIFE[2])

    assert len(calls) == 2  # first INSERT lost, second attempt updated the winner's row
    with other_pod.session() as db:
        row = db.get(IncidentFact, "INC-2026-001")
        assert row.status == "REPORTED" and row.time_to_dispatch_seconds == 120.0
