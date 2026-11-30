"""Dispatch service: the queue worker that assigns the nearest free team + vehicle to a verified incident.

For every message on ``dispatch.requests``:
  1. (optional) wait PROCESSING_DELAY_SECONDS  - "route calculation + confirming with the team"
  2. check the incident is still VERIFIED      - makes redelivered messages harmless
  3. GET available responders and vehicles     - Responder / Vehicle services
  4. POST both lists to Location /nearest      - sorted by Haversine distance
  5. claim the nearest responder, then vehicle - atomic claim; on 409 try the next one
  6. publish dispatch.assigned                 - Incident, Notification, Analytics, Audit react

The message is acked only after step 6, so if this pod dies mid-way another pod
redoes the work. This queue's depth is what the HPA scales on (2 -> 6 pods).

A second consumer frees units when an incident is RESOLVED or CANCELLED.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from prometheus_client import Counter, Histogram
from pydantic import BaseModel, Field

from drukcommon import DISPATCH_QUEUE, Event, Principal, Role, create_app, create_event_bus, require_roles
from drukcommon.config import env_float, env_int
from drukcommon.http import service_client
from drukcommon.metrics import trace_exemplar
from drukcommon.timeutil import iso, parse_iso, utcnow

log = logging.getLogger("dispatch")
bus = create_event_bus("dispatch")

PROCESSING_DELAY_SECONDS = env_float("PROCESSING_DELAY_SECONDS", 0.0)
MAX_ATTEMPTS = env_int("DISPATCH_MAX_ATTEMPTS", 3)
RETRY_DELAY_SECONDS = env_float("DISPATCH_RETRY_DELAY_SECONDS", 5.0)
CLAIM_CANDIDATES = env_int("DISPATCH_CLAIM_CANDIDATES", 5)

# Which vehicle kinds suit which incident; anything else is a fallback.
VEHICLE_PREFERENCE: dict[str, list[str]] = {
    "FIRE": ["FIRE_TRUCK"],
    "MEDICAL": ["AMBULANCE"],
    "ACCIDENT": ["AMBULANCE", "POLICE"],
    "FLOOD": ["RESCUE", "AMBULANCE"],
    "GLOF": ["RESCUE", "AMBULANCE"],
    "LANDSLIDE": ["RESCUE", "AMBULANCE"],
    "EARTHQUAKE": ["RESCUE", "AMBULANCE"],
}

TIME_TO_DISPATCH = Histogram(
    "drukrescue_time_to_dispatch_seconds",
    "Seconds from an incident being reported to a team being assigned",
    buckets=(1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600),
)
OUTCOMES = Counter("drukrescue_dispatch_outcomes_total", "Dispatch attempts by outcome", ["outcome"])

_clients: dict[str, httpx.Client] = {}


def client(service: str) -> httpx.Client:
    if service not in _clients:
        _clients[service] = service_client(service)
    return _clients[service]


@dataclass
class Assignment:
    responder: dict
    vehicle: dict


# --- the dispatch algorithm ---------------------------------------------------------------
def rank(origin: dict, units: list[dict]) -> list[dict]:
    res = client("location").post("/location/nearest", json={"origin": origin, "units": units})
    res.raise_for_status()
    return res.json()["results"]


def prefer_vehicle_kinds(ranked: list[dict], incident_type: str) -> list[dict]:
    preferred = VEHICLE_PREFERENCE.get(incident_type, [])
    # sorted() is stable: within each group, nearest stays first.
    return sorted(ranked, key=lambda v: preferred.index(v["kind"]) if v.get("kind") in preferred else len(preferred))


def claim_first(service: str, collection: str, candidates: list[dict], incident_id: str) -> dict | None:
    for unit in candidates[:CLAIM_CANDIDATES]:
        res = client(service).post(f"/{collection}/{unit['id']}/claim", json={"incident_id": incident_id})
        if res.status_code == 409:
            continue  # another Dispatch pod got there first; try the next nearest
        res.raise_for_status()
        return {**unit, **res.json()}
    return None


def release(service: str, collection: str, unit_id: int, incident_id: str) -> None:
    try:
        client(service).post(f"/{collection}/{unit_id}/release", json={"incident_id": incident_id})
    except httpx.HTTPError:
        log.exception("could not release unit", extra={"service": service, "unit_id": unit_id})


def find_and_claim(req: dict) -> Assignment | None:
    incident_id = req["incident_id"]
    origin = {"lat": req["lat"], "lng": req["lng"]}

    res = client("responder").get("/responders", params={"status": "AVAILABLE"})
    res.raise_for_status()
    excluded = set(req.get("excluded_responder_ids") or [])
    responders = [r for r in res.json() if r["id"] not in excluded]
    res = client("vehicle").get("/vehicles", params={"status": "AVAILABLE"})
    res.raise_for_status()
    vehicles = res.json()
    if not responders or not vehicles:
        return None

    responder = claim_first("responder", "responders", rank(origin, responders), incident_id)
    if responder is None:
        return None
    vehicle = claim_first("vehicle", "vehicles", prefer_vehicle_kinds(rank(origin, vehicles), req.get("type", "")), incident_id)
    if vehicle is None:
        release("responder", "responders", responder["id"], incident_id)
        return None
    return Assignment(responder, vehicle)


def retry_later(req: dict, reason: str) -> None:
    attempt = int(req.get("attempt", 1))
    if attempt >= MAX_ATTEMPTS:
        OUTCOMES.labels("unassigned").inc()
        log.warning("giving up on incident", extra={"incident_id": req["incident_id"], "reason": reason})
        bus.publish("dispatch.unassigned", {"incident_id": req["incident_id"], "reason": reason, "attempts": attempt})
        return
    OUTCOMES.labels("retried").inc()
    log.info("will retry", extra={"incident_id": req["incident_id"], "reason": reason, "attempt": attempt})
    time.sleep(RETRY_DELAY_SECONDS)
    bus.enqueue(DISPATCH_QUEUE, "dispatch.requested", {**req, "attempt": attempt + 1})


@bus.consumer(DISPATCH_QUEUE)
def handle_dispatch_request(event: Event) -> None:
    req = event.data
    incident_id = req["incident_id"]
    if PROCESSING_DELAY_SECONDS:
        time.sleep(PROCESSING_DELAY_SECONDS)

    try:
        res = client("incident").get(f"/incidents/{incident_id}")
        if res.status_code == 404:
            OUTCOMES.labels("skipped").inc()
            return
        res.raise_for_status()
        incident = res.json()
        if incident["status"] != "VERIFIED":
            OUTCOMES.labels("skipped").inc()
            log.info("incident no longer needs dispatch", extra={"incident_id": incident_id, "status": incident["status"]})
            return
        assignment = find_and_claim(req)
    except httpx.HTTPError:
        log.exception("dependency failed during dispatch", extra={"incident_id": incident_id})
        retry_later(req, "A dependency was unavailable")
        return

    if assignment is None:
        retry_later(req, "No free responder and vehicle")
        return

    payload = assigned_payload(req, incident, assignment, manual=False)
    publish_assignment(payload, outcome="assigned")  # raises after releasing units; message is redelivered


def assigned_payload(req: dict, incident: dict, assignment: Assignment, *, manual: bool) -> dict:
    """The dispatch.assigned payload (docs/events.md). ``req`` is the queue message, or for manual
    dispatch the same fields taken from the incident itself."""
    reported_at = parse_iso(req.get("reported_at")) or parse_iso(incident.get("created_at")) or utcnow()
    seconds = max((utcnow() - reported_at).total_seconds(), 0.0)
    r, v = assignment.responder, assignment.vehicle
    return {
        "incident_id": req["incident_id"],
        "incident_type": req.get("type"),
        "severity": req.get("severity"),
        "district": req.get("district"),
        "location_name": req.get("location_name"),
        "reporter_id": req.get("reporter_id") or incident.get("reporter_id"),
        "responder_id": r["id"],
        "responder_user_id": r.get("user_id"),
        "responder_name": r.get("name"),
        "team": r.get("team"),
        "vehicle_id": v["id"],
        "vehicle_name": v.get("registration"),
        "vehicle_kind": v.get("kind"),
        "distance_km": r.get("distance_km"),
        "eta_minutes": max(r.get("eta_minutes") or 0, v.get("eta_minutes") or 0) or None,
        "time_to_dispatch_seconds": round(seconds, 2),
        "assigned_at": iso(utcnow()),
        "manual": manual,
    }


def publish_assignment(payload: dict, *, outcome: str) -> None:
    incident_id = payload["incident_id"]
    try:
        bus.publish("dispatch.assigned", payload)
    except Exception:
        # Don't leave units stuck BUSY.
        release("responder", "responders", payload["responder_id"], incident_id)
        release("vehicle", "vehicles", payload["vehicle_id"], incident_id)
        raise
    TIME_TO_DISPATCH.observe(payload["time_to_dispatch_seconds"], exemplar=trace_exemplar())
    OUTCOMES.labels(outcome).inc()
    log.info("dispatched", extra={"incident_id": incident_id, "responder_id": payload["responder_id"],
                                  "vehicle_id": payload["vehicle_id"], "manual": payload["manual"],
                                  "time_to_dispatch_seconds": payload["time_to_dispatch_seconds"]})


@bus.consumer("dispatch.releases", ["incident.status_changed", "dispatch.release_requested"])
def handle_release(event: Event) -> None:
    data = event.data
    if event.type == "incident.status_changed" and data.get("status") not in ("RESOLVED", "CANCELLED"):
        return
    incident_id = data.get("incident_id") or data.get("id")
    for service, collection, key in (("responder", "responders", "assigned_responder_id"),
                                     ("vehicle", "vehicles", "assigned_vehicle_id")):
        unit_id = data.get(key)
        if unit_id is None:
            continue
        res = client(service).post(f"/{collection}/{unit_id}/release", json={"incident_id": incident_id})
        if res.status_code != 404:
            res.raise_for_status()  # let the bus retry once, then dead-letter
    log.info("units released", extra={"incident_id": incident_id})


# --- HTTP ---------------------------------------------------------------------------------
router = APIRouter(prefix="/dispatch", tags=["dispatch"])
admin = require_roles(Role.ADMIN)


@router.get("/config")
def config(_: Principal = Depends(admin)):
    return {
        "processing_delay_seconds": PROCESSING_DELAY_SECONDS,
        "max_attempts": MAX_ATTEMPTS,
        "retry_delay_seconds": RETRY_DELAY_SECONDS,
        "vehicle_preference": VEHICLE_PREFERENCE,
    }


class ManualDispatch(BaseModel):
    incident_id: str = Field(min_length=1, max_length=32)
    responder_id: int = Field(gt=0)
    vehicle_id: int = Field(gt=0)


def _claim_chosen(service: str, collection: str, unit_id: int, incident_id: str) -> dict:
    """Claim exactly the unit the admin picked (claim_first with one candidate). 404/409 become HTTP errors."""
    try:
        unit = claim_first(service, collection, [{"id": unit_id}], incident_id)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{service.capitalize()} {unit_id} not found") from None
        raise
    if unit is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{service.capitalize()} {unit_id} is not available")
    return unit


def _with_distance(origin: dict, unit: dict) -> dict:
    """Add distance_km / eta_minutes from Location. Nice to have, so never fail the dispatch over it."""
    try:
        return {**unit, **rank(origin, [unit])[0]}
    except (httpx.HTTPError, LookupError, KeyError):
        log.warning("could not rank manually chosen unit", extra={"unit_id": unit.get("id")})
        return unit


@router.post("/manual")
def manual_dispatch(body: ManualDispatch, principal: Principal = Depends(admin)):
    """Admin picks the responder + vehicle for a VERIFIED incident (e.g. after dispatch.unassigned).

    Uses the same atomic claims as the queue worker, so it can't double-book a unit that an
    automatic Dispatch pod is claiming at the same moment: whoever loses gets 409.
    """
    incident_id = body.incident_id
    try:
        res = client("incident").get(f"/incidents/{incident_id}")
        if res.status_code == 404:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
        res.raise_for_status()
        incident = res.json()
        if incident["status"] != "VERIFIED":
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"Incident is {incident['status']}; only VERIFIED incidents can be dispatched")

        responder = _claim_chosen("responder", "responders", body.responder_id, incident_id)
        try:
            vehicle = _claim_chosen("vehicle", "vehicles", body.vehicle_id, incident_id)
        except Exception:
            release("responder", "responders", responder["id"], incident_id)
            raise
    except httpx.HTTPError:
        log.exception("dependency failed during manual dispatch", extra={"incident_id": incident_id})
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "A dependency was unavailable, try again") from None

    origin = {"lat": incident.get("lat"), "lng": incident.get("lng")}
    if origin["lat"] is not None and origin["lng"] is not None:
        responder, vehicle = _with_distance(origin, responder), _with_distance(origin, vehicle)

    req = {
        "incident_id": incident_id, "type": incident.get("type"), "severity": incident.get("severity"),
        "district": incident.get("district"), "location_name": incident.get("location_name"),
        "reporter_id": incident.get("reporter_id"),
    }
    payload = assigned_payload(req, incident, Assignment(responder, vehicle), manual=True)
    try:
        publish_assignment(payload, outcome="manual")
    except Exception:
        log.exception("could not publish manual dispatch", extra={"incident_id": incident_id})
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not publish the assignment, try again") from None
    log.info("manual dispatch", extra={"incident_id": incident_id, "admin_id": principal.user_id})
    return payload


def _close_clients() -> None:
    for c in _clients.values():
        c.close()


app = create_app(service="dispatch", title="DrukRescue Dispatch", bus=bus, on_shutdown=[_close_clients])
app.include_router(router)
