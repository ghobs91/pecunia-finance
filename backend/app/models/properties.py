"""Real estate: a home (or other property) and its dated market valuations.

A property is not a ``FinancialAccount``: its value comes from an external AVM
(Bridge/Zillow) or a manual entry, and its equity is the market value minus the
balance of one linked mortgage account. Keeping it separate avoids inventing a
fake account and makes the mortgage link explicit.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Property(Base):
    __tablename__ = "property"
    __table_args__ = (Index("ix_property_household_created", "household_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120), default="Home")
    address_line1: Mapped[str] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(32))
    postal_code: Mapped[str] = mapped_column(String(16))
    country: Mapped[str] = mapped_column(String(2), default="US")
    apn: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Numeric(9, 6), nullable=True)
    longitude: Mapped[float | None] = mapped_column(Numeric(9, 6), nullable=True)

    # Latest known market value. Dated history lives in PropertyValuation.
    market_value: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    market_value_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    market_value_as_of: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    mortgage_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("financial_account.id", ondelete="SET NULL"), nullable=True, index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    mortgage_account = relationship("FinancialAccount", foreign_keys=[mortgage_account_id])
    valuations: Mapped[list["PropertyValuation"]] = relationship(
        back_populates="property",
        cascade="all, delete-orphan",
        order_by="PropertyValuation.as_of_date",
    )


class PropertyValuation(Base):
    """One dated market value per property. Repeated refreshes on the same day
    update the row instead of stacking duplicates."""

    __tablename__ = "property_valuation"
    __table_args__ = (
        UniqueConstraint("property_id", "as_of_date", name="uq_property_valuation_date"),
        Index("ix_property_valuation_property_date", "property_id", "as_of_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    property_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("property.id", ondelete="CASCADE"), index=True
    )
    as_of_date: Mapped[date] = mapped_column(Date)
    market_value: Mapped[float] = mapped_column(Numeric(18, 2))
    source: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    property: Mapped[Property] = relationship(back_populates="valuations")
