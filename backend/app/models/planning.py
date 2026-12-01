"""Planning tables: goals, cash-reserve policy, and allocation targets."""

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Numeric, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.database import Base


class FinancialGoal(Base):
    __tablename__ = "financial_goal"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    goal_type: Mapped[str] = mapped_column(String(30), default="custom", nullable=False)
    target_amount: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Where the money for this goal actually sits. Progress is measured from
    # this account's recorded balance; without it a goal has no measured value.
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("financial_account.id", ondelete="SET NULL"), nullable=True, index=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CashReservePolicy(Base):
    __tablename__ = "cash_reserve_policy"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), unique=True, index=True
    )
    # Emergency fund target expressed in months of essential expenses.
    target_months: Mapped[float] = mapped_column(Numeric(8, 2), default=6, nullable=False)
    # Account types that count toward the cash reserve.
    included_account_types: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )
    # Fraction (0-1) of brokerage cash to optionally count, conservative default 0.
    brokerage_cash_fraction: Mapped[float] = mapped_column(Numeric(5, 4), default=0, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssetAllocationTarget(Base):
    __tablename__ = "asset_allocation_target"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(30), nullable=False)
    target_percent: Mapped[float] = mapped_column(Numeric(8, 4), nullable=False)
    # Optional scope: account types this target applies to.
    scope_account_types: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Budget(Base):
    """A monthly spending ceiling for one category, or for all spending when
    ``category_id`` is NULL."""

    __tablename__ = "budget"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("category.id", ondelete="CASCADE"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False)
    period: Mapped[str] = mapped_column(String(20), default="monthly", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
