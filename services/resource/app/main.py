"""Resource service: relief supplies (medical kits, blankets, water, ...) per district warehouse.

Any logged-in user can read stock levels; only admins change them. Quantities only change
through POST /resources/{id}/adjust, which is atomic, so two admins issuing supplies at the
same moment can never take the stock below zero.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base, Item, Stock
from drukcommon import Database, Principal, Role, create_app, get_principal, require_roles
from drukcommon.metrics import register_scrape_time_gauge
from drukcommon.timeutil import iso, utcnow

log = logging.getLogger("resource")

database = Database.from_settings()
get_db = database.get_db

admin = require_roles(Role.ADMIN)

MAX_QUANTITY = 1_000_000_000  # fits PostgreSQL's 32-bit INTEGER


# --- request bodies -----------------------------------------------------------------------
class StockCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    item: Item
    district: str = Field(min_length=2, max_length=64)
    quantity: int = Field(default=0, ge=0, le=MAX_QUANTITY)
    unit: str = Field(min_length=1, max_length=16)
    low_stock_threshold: int = Field(default=0, ge=0, le=MAX_QUANTITY)


class StockUpdate(BaseModel):
    """Quantity is deliberately missing: it only changes through /adjust."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    unit: str | None = Field(default=None, min_length=1, max_length=16)
    low_stock_threshold: int | None = Field(default=None, ge=0, le=MAX_QUANTITY)


class Adjust(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    delta: int = Field(ge=-MAX_QUANTITY, le=MAX_QUANTITY)
    reason: str = Field(min_length=1, max_length=200)

    @field_validator("delta")
    @classmethod
    def not_zero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("delta cannot be 0")
        return value


# --- helpers ------------------------------------------------------------------------------
def to_out(s: Stock) -> dict:
    return {
        "id": s.id, "item": s.item, "district": s.district, "quantity": s.quantity, "unit": s.unit,
        "low_stock_threshold": s.low_stock_threshold, "low_stock": s.quantity <= s.low_stock_threshold,
        "updated_at": iso(s.updated_at),
    }


def get_or_404(db: Session, stock_id: int) -> Stock:
    s = db.get(Stock, stock_id)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resource not found")
    return s


# --- routes -------------------------------------------------------------------------------
router = APIRouter(prefix="/resources", tags=["resources"])


@router.get("")
def list_resources(
    district: str | None = Query(default=None, max_length=64),
    item: Item | None = None,
    _: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    q = select(Stock).order_by(Stock.district, Stock.item)
    if district:
        q = q.where(Stock.district == district)
    if item:
        q = q.where(Stock.item == item)
    return [to_out(s) for s in db.scalars(q)]


# Declared before /{stock_id} so "low-stock" isn't parsed as an id.
@router.get("/low-stock")
def low_stock(_: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    q = select(Stock).where(Stock.quantity <= Stock.low_stock_threshold).order_by(Stock.district, Stock.item)
    return [to_out(s) for s in db.scalars(q)]


@router.get("/{stock_id}")
def get_one(stock_id: int, _: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return to_out(get_or_404(db, stock_id))


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: StockCreate, _: Principal = Depends(admin), db: Session = Depends(get_db)):
    s = Stock(**body.model_dump())
    db.add(s)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"{body.district} already has a {body.item} entry") from None
    return to_out(s)


@router.patch("/{stock_id}")
def patch(stock_id: int, body: StockUpdate, _: Principal = Depends(admin), db: Session = Depends(get_db)):
    s = get_or_404(db, stock_id)
    changes = body.model_dump(exclude_unset=True)
    nulled = [k for k, v in changes.items() if v is None]
    if nulled:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Cannot be null: {', '.join(nulled)}")
    for key, value in changes.items():
        setattr(s, key, value)
    db.commit()
    return to_out(s)


@router.post("/{stock_id}/adjust")
def adjust(stock_id: int, body: Adjust, principal: Principal = Depends(admin), db: Session = Depends(get_db)):
    """Add (delta > 0) or issue (delta < 0) stock.

    One conditional UPDATE, not read-then-write: the database checks and changes the row in a
    single step, so concurrent requests can't both pass the check and overdraw the stock.
    (Same idea as ``claim`` in the responder service.)
    """
    new_quantity = Stock.quantity + body.delta
    result = db.execute(
        update(Stock)
        .where(Stock.id == stock_id, new_quantity >= 0, new_quantity <= MAX_QUANTITY)
        .values(quantity=new_quantity, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    db.commit()
    if result.rowcount == 0:
        s = get_or_404(db, stock_id)
        limit = "below 0" if body.delta < 0 else f"above {MAX_QUANTITY}"
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Only {s.quantity} {s.unit} in stock; {body.delta:+d} would take it {limit}")
    s = get_or_404(db, stock_id)
    log.info("stock adjusted", extra={"stock_id": stock_id, "item": s.item, "district": s.district, "delta": body.delta,
                                      "quantity": s.quantity, "reason": body.reason, "admin_id": principal.user_id})
    return to_out(s)


# --- metrics ------------------------------------------------------------------------------
def _quantities():
    with database.session() as db:
        rows = db.execute(select(Stock.item, Stock.district, Stock.quantity)).all()
    return [((item, district), quantity) for item, district, quantity in rows]


def _low_stock_count():
    with database.session() as db:
        n = db.scalar(select(func.count()).select_from(Stock).where(Stock.quantity <= Stock.low_stock_threshold))
    return [((), n or 0)]


register_scrape_time_gauge("drukrescue_resource_quantity", "Relief supplies in stock", ["item", "district"], _quantities)
register_scrape_time_gauge("drukrescue_resource_low_stock", "Stock entries at or below their threshold", [], _low_stock_count)

app = create_app(service="resource", title="DrukRescue Resource", database=database, models_base=Base)
app.include_router(router)
