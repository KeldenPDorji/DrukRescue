"""Alert service: area-wide warnings issued by the command centre.

  admin POST /alerts -> saved -> publishes alert.issued (Notification tells every user)
  admin POST /alerts/{id}/cancel -> cancelled_at set -> publishes alert.cancelled
  anyone GET /alerts?district=&active=true

As in Incident, the alert is committed *before* the event is published, so a RabbitMQ
outage never loses an alert that the API reported as created.
"""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from prometheus_client import Counter
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Alert, AlertSeverity, Base
from drukcommon import Database, Principal, Role, create_app, create_event_bus, get_principal, require_roles
from drukcommon.timeutil import as_utc, iso, utcnow

log = logging.getLogger("alert")

database = Database.from_settings()
get_db = database.get_db
bus = create_event_bus("alert")

admin = require_roles(Role.ADMIN)

ALERTS_ISSUED = Counter("drukrescue_alerts_issued_total", "Alerts issued by the command centre", ["severity"])


class AlertCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    message: str = Field(min_length=3, max_length=1000)
    district: str | None = Field(default=None, max_length=64)  # null = nationwide
    severity: AlertSeverity = AlertSeverity.HIGH
    expires_at: datetime | None = None

    @field_validator("district")
    @classmethod
    def blank_is_nationwide(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return v.strip() or None

    @field_validator("expires_at")
    @classmethod
    def must_be_future(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        v = as_utc(v)
        if v <= utcnow():
            raise ValueError("expires_at must be in the future")
        return v


def is_active(a: Alert) -> bool:
    expires = as_utc(a.expires_at)
    return a.cancelled_at is None and (expires is None or expires > utcnow())


def to_out(a: Alert) -> dict:
    return {
        "id": a.id, "title": a.title, "message": a.message, "district": a.district, "severity": a.severity,
        "issued_by": a.issued_by, "issued_at": iso(a.issued_at), "expires_at": iso(a.expires_at),
        "cancelled_at": iso(a.cancelled_at), "active": is_active(a),
    }


def get_or_404(db: Session, alert_id: int) -> Alert:
    a = db.get(Alert, alert_id)
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    return a


def publish(routing_key: str, data: dict) -> None:
    try:
        bus.publish(routing_key, data)
    except Exception:
        log.exception("could not publish event", extra={"event_type": routing_key, "alert_id": data.get("alert_id")})


router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("")
def list_alerts(
    district: str | None = Query(default=None, max_length=64),
    active: bool | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    _: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    q = select(Alert).order_by(Alert.issued_at.desc(), Alert.id.desc()).limit(limit)
    if district:
        # A district's citizens also need the nationwide alerts.
        q = q.where(or_(Alert.district == district, Alert.district.is_(None)))
    if active is True:
        q = q.where(Alert.cancelled_at.is_(None), or_(Alert.expires_at.is_(None), Alert.expires_at > utcnow()))
    elif active is False:
        q = q.where(or_(Alert.cancelled_at.is_not(None), Alert.expires_at <= utcnow()))
    return [to_out(a) for a in db.scalars(q)]


@router.get("/{alert_id}")
def get_one(alert_id: int, _: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return to_out(get_or_404(db, alert_id))


@router.post("", status_code=status.HTTP_201_CREATED)
def issue(body: AlertCreate, principal: Principal = Depends(admin), db: Session = Depends(get_db)):
    a = Alert(**body.model_dump(), issued_by=principal.user_id, issued_at=utcnow())
    db.add(a)
    db.commit()
    ALERTS_ISSUED.labels(a.severity).inc()
    log.info("alert issued", extra={"alert_id": a.id, "severity": a.severity, "district": a.district})
    publish("alert.issued", {
        "alert_id": a.id, "title": a.title, "message": a.message, "district": a.district,
        "severity": a.severity, "issued_by": a.issued_by, "expires_at": iso(a.expires_at),
    })
    return to_out(a)


@router.post("/{alert_id}/cancel")
def cancel(alert_id: int, principal: Principal = Depends(admin), db: Session = Depends(get_db)):
    a = get_or_404(db, alert_id)
    if a.cancelled_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Alert is already cancelled")
    a.cancelled_at = utcnow()
    a.cancelled_by = principal.user_id
    db.commit()
    log.info("alert cancelled", extra={"alert_id": a.id})
    publish("alert.cancelled", {"alert_id": a.id, "district": a.district, "cancelled_by": principal.user_id,
                                "cancelled_at": iso(a.cancelled_at)})
    return to_out(a)


app = create_app(service="alert", title="DrukRescue Alert", database=database, models_base=Base, bus=bus)
app.include_router(router)
