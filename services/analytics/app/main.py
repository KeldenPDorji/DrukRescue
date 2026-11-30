"""Analytics service: incident statistics for the Command Centre.

Consumes incident/dispatch events and keeps its own read model (one IncidentFact row per incident).
It never queries another service's database: that is the "own data" rule.

Events can arrive twice or out of order, and in the demo two pods consume the same queue. So every
update is an idempotent upsert:
  - the row is locked while it is changed (two pods can't overwrite each other)
  - a status only replaces an older one (compared by the incident's updated_at)
  - timestamps only move forward
Event payloads are documented in docs/events.md.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base, IncidentFact
from drukcommon import Database, Event, Principal, Role, create_app, create_event_bus, require_roles
from drukcommon.timeutil import as_utc, parse_iso

log = logging.getLogger("analytics")

database = Database.from_settings()
get_db = database.get_db
bus = create_event_bus("analytics")

TERMINAL = {"RESOLVED", "CANCELLED"}


# --- read model -----------------------------------------------------------------------------
def later(current: datetime | None, new: datetime | None) -> datetime | None:
    """The later of two timestamps, so a late or repeated event never moves one backwards."""
    current, new = as_utc(current), as_utc(new)
    if current is None or new is None:
        return current or new
    return max(current, new)


def upsert(incident_id: str, apply: Callable[[IncidentFact], None]) -> None:
    for attempt in (1, 2):
        with database.session() as db:
            fact = db.get(IncidentFact, incident_id, with_for_update=True)  # row lock on PostgreSQL
            if fact is None:
                fact = IncidentFact(incident_id=incident_id)
                db.add(fact)
            apply(fact)
            try:
                db.commit()
                return
            except IntegrityError:
                # Another pod inserted the same incident between our SELECT and INSERT: apply on top of its row.
                db.rollback()
                if attempt == 2:
                    raise


def apply_snapshot(fact: IncidentFact, event: Event) -> None:
    """incident.created and incident.status_changed both carry the full incident."""
    data = event.data
    fact.type = data.get("type") or fact.type
    fact.severity = data.get("severity") or fact.severity
    fact.district = data.get("district") or fact.district
    fact.reported_at = parse_iso(data.get("created_at")) or fact.reported_at

    status, at = data.get("status"), parse_iso(data.get("updated_at") or event.occurred_at)
    if status and (fact.status_at is None or (at and at >= as_utc(fact.status_at))):
        fact.status, fact.status_at = status, at
    if status in TERMINAL:
        fact.resolved_at = later(fact.resolved_at, parse_iso(data.get("resolved_at")) or at)


def apply_assignment(fact: IncidentFact, event: Event) -> None:
    data = event.data
    fact.type = fact.type or data.get("incident_type")
    fact.severity = fact.severity or data.get("severity")
    fact.district = fact.district or data.get("district")

    assigned_at = parse_iso(data.get("assigned_at") or event.occurred_at)
    seconds = data.get("time_to_dispatch_seconds")
    # A rejected job is dispatched again: the latest assignment is the one that counts.
    if fact.dispatched_at is None or (assigned_at and assigned_at >= as_utc(fact.dispatched_at)):
        fact.dispatched_at, fact.time_to_dispatch_seconds = assigned_at, seconds
    if fact.reported_at is None and assigned_at and seconds is not None:
        # incident.created hasn't arrived yet; it will replace this with the exact time.
        fact.reported_at = assigned_at - timedelta(seconds=seconds)
    if fact.status is None:
        fact.status = "DISPATCHED"  # status_at stays empty, so any snapshot replaces it


@bus.consumer("analytics.events", ["incident.created", "incident.status_changed", "dispatch.assigned"])
def on_event(event: Event) -> None:
    is_assignment = event.type == "dispatch.assigned"
    incident_id = event.data.get("incident_id" if is_assignment else "id")
    if not incident_id:
        log.warning("event without an incident id ignored", extra={"event_id": event.id, "event_type": event.type})
        return
    handler = apply_assignment if is_assignment else apply_snapshot
    upsert(incident_id, lambda fact: handler(fact, event))


# --- statistics -----------------------------------------------------------------------------
def percentile(sorted_values: list[float], p: float) -> float | None:
    """Linear interpolation between ranks (the same definition as PostgreSQL's percentile_cont)."""
    if not sorted_values:
        return None
    rank = p * (len(sorted_values) - 1)
    low = int(rank)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (rank - low)


router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/stats")
def stats(
    since: datetime | None = Query(default=None, description="Only incidents reported at or after this ISO datetime"),
    _: Principal = Depends(require_roles(Role.ADMIN)),
    db: Session = Depends(get_db),
):
    def only_recent(q):
        return q.where(IncidentFact.reported_at >= as_utc(since)) if since else q

    def count_by(column) -> dict[str, int]:
        rows = db.execute(only_recent(select(column, func.count()).group_by(column))).all()
        return {value or "UNKNOWN": n for value, n in rows}

    times = sorted(db.scalars(only_recent(
        select(IncidentFact.time_to_dispatch_seconds).where(IncidentFact.time_to_dispatch_seconds.is_not(None))
    )))
    p95 = percentile(times, 0.95)
    return {
        "total": db.scalar(only_recent(select(func.count()).select_from(IncidentFact))),
        "by_type": count_by(IncidentFact.type),
        "by_status": count_by(IncidentFact.status),
        "by_district": count_by(IncidentFact.district),
        "avg_time_to_dispatch_seconds": round(sum(times) / len(times), 2) if times else None,
        "p95_time_to_dispatch_seconds": round(p95, 2) if p95 is not None else None,
    }


app = create_app(service="analytics", title="DrukRescue Analytics", database=database, models_base=Base, bus=bus)
app.include_router(router)
