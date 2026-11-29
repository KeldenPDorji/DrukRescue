"""Shelter service: evacuation shelters, their capacity and how full they are.

Citizens call GET /shelters/nearby to find the closest open shelters with free beds.
Distances come from the Location service (the same call Dispatch makes), so the
distance maths lives in one place. Writes are ADMIN-only (the gateway checks too).
"""

from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base, Shelter
from drukcommon import Database, Principal, Role, create_app, get_principal, require_roles
from drukcommon.http import service_client
from drukcommon.metrics import register_scrape_time_gauge
from drukcommon.timeutil import iso

log = logging.getLogger("shelter")

database = Database.from_settings()
get_db = database.get_db

admin = require_roles(Role.ADMIN)

_clients: dict[str, httpx.Client] = {}


def client(service: str) -> httpx.Client:
    if service not in _clients:
        _clients[service] = service_client(service)
    return _clients[service]


# --- request bodies -----------------------------------------------------------------------
class ShelterCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    district: str = Field(min_length=2, max_length=64)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    capacity: int = Field(ge=0, le=100_000)
    occupied: int = Field(default=0, ge=0, le=100_000)
    contact_phone: str | None = Field(default=None, max_length=32, pattern=r"^[0-9+\- ()]+$")
    is_open: bool = True

    @model_validator(mode="after")
    def fits(self):
        if self.occupied > self.capacity:
            raise ValueError("occupied cannot be more than capacity")
        return self


class ShelterUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    district: str | None = Field(default=None, min_length=2, max_length=64)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    capacity: int | None = Field(default=None, ge=0, le=100_000)
    occupied: int | None = Field(default=None, ge=0, le=100_000)
    contact_phone: str | None = Field(default=None, max_length=32, pattern=r"^[0-9+\- ()]+$")
    is_open: bool | None = None

    @model_validator(mode="after")
    def fits(self):
        if self.capacity is not None and self.occupied is not None and self.occupied > self.capacity:
            raise ValueError("occupied cannot be more than capacity")
        return self


# --- helpers ------------------------------------------------------------------------------
def to_out(s: Shelter) -> dict:
    return {
        "id": s.id, "name": s.name, "district": s.district, "lat": s.lat, "lng": s.lng,
        "capacity": s.capacity, "occupied": s.occupied, "free": max(s.capacity - s.occupied, 0),
        "contact_phone": s.contact_phone, "is_open": s.is_open, "updated_at": iso(s.updated_at),
    }


def get_or_404(db: Session, shelter_id: int) -> Shelter:
    s = db.get(Shelter, shelter_id)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shelter not found")
    return s


def commit_or_409(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A shelter with that name already exists") from None


# --- routes -------------------------------------------------------------------------------
router = APIRouter(prefix="/shelters", tags=["shelters"])


@router.get("")
def list_shelters(
    district: str | None = Query(default=None, max_length=64),
    open_only: bool = False,
    _: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    q = select(Shelter).order_by(Shelter.district, Shelter.name)
    if district:
        q = q.where(Shelter.district == district)
    if open_only:
        q = q.where(Shelter.is_open.is_(True))
    return [to_out(s) for s in db.scalars(q)]


@router.get("/nearby")
def nearby(
    lat: float = Query(ge=-90, le=90),
    lng: float = Query(ge=-180, le=180),
    limit: int = Query(default=5, ge=1, le=50),
    _: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """Open shelters with free beds, nearest first, each with distance_km and free."""
    candidates = [to_out(s) for s in db.scalars(
        select(Shelter).where(Shelter.is_open.is_(True), Shelter.occupied < Shelter.capacity)
    )]
    if not candidates:
        return []
    try:
        res = client("location").post("/location/nearest", json={
            "origin": {"lat": lat, "lng": lng}, "units": candidates, "limit": limit,
        })
        res.raise_for_status()
    except httpx.HTTPError:
        log.exception("location service unavailable")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Location service unavailable") from None
    return res.json()["results"]


@router.get("/{shelter_id}")
def get_one(shelter_id: int, _: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return to_out(get_or_404(db, shelter_id))


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: ShelterCreate, _: Principal = Depends(admin), db: Session = Depends(get_db)):
    s = Shelter(**body.model_dump())
    db.add(s)
    commit_or_409(db)
    return to_out(s)


@router.patch("/{shelter_id}")
def patch(shelter_id: int, body: ShelterUpdate, _: Principal = Depends(admin), db: Session = Depends(get_db)):
    s = get_or_404(db, shelter_id)
    changes = body.model_dump(exclude_unset=True)
    nulled = [k for k, v in changes.items() if v is None and k != "contact_phone"]
    if nulled:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Cannot be null: {', '.join(nulled)}")
    occupied = changes.get("occupied", s.occupied)
    capacity = changes.get("capacity", s.capacity)
    if occupied > capacity:
        raise HTTPException(status.HTTP_409_CONFLICT, f"occupied ({occupied}) cannot be more than capacity ({capacity})")
    for key, value in changes.items():
        setattr(s, key, value)
    commit_or_409(db)
    return to_out(s)


@router.delete("/{shelter_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(shelter_id: int, _: Principal = Depends(admin), db: Session = Depends(get_db)):
    db.delete(get_or_404(db, shelter_id))
    db.commit()


# --- metrics ------------------------------------------------------------------------------
def _free_beds_by_district():
    with database.session() as db:
        rows = db.execute(
            select(Shelter.district, func.sum(Shelter.capacity - Shelter.occupied))
            .where(Shelter.is_open.is_(True)).group_by(Shelter.district)
        ).all()
    return [((district,), free or 0) for district, free in rows]


register_scrape_time_gauge("drukrescue_shelter_free_beds", "Free beds in open shelters", ["district"],
                           _free_beds_by_district)

app = create_app(service="shelter", title="DrukRescue Shelter", database=database, models_base=Base)
app.include_router(router)
