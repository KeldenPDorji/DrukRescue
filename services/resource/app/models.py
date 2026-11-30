from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from drukcommon.timeutil import utcnow


class Base(DeclarativeBase):
    pass


class Item(StrEnum):
    MEDICAL_KIT = "MEDICAL_KIT"
    BLANKET = "BLANKET"
    WATER = "WATER"
    FOOD = "FOOD"
    TENT = "TENT"
    OTHER = "OTHER"


class Stock(Base):
    """How much of one item is held in one district's warehouse."""

    __tablename__ = "stock"
    __table_args__ = (
        UniqueConstraint("item", "district", name="uq_stock_item_district"),
        # Last line of defence: even a bug in the service can't store a negative quantity.
        CheckConstraint("quantity >= 0", name="ck_stock_quantity"),
        CheckConstraint("low_stock_threshold >= 0", name="ck_stock_threshold"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    item: Mapped[str] = mapped_column(String(16), index=True)
    district: Mapped[str] = mapped_column(String(64), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    unit: Mapped[str] = mapped_column(String(16))  # "kits", "litres", "packs", ...
    low_stock_threshold: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
