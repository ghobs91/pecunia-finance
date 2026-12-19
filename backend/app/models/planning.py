"""Planning tables: goals, cash-reserve policy, and allocation targets."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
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
    included_account_types: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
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


class HouseholdProfile(Base):
    """Household facts the advisor needs but transaction data cannot supply.

    One row per household. Everything here is optional; the advisor falls back
    to measured income/spending and states which inputs were assumed.
    """

    __tablename__ = "household_profile"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), unique=True, index=True
    )
    # Used for horizon and risk capacity; a couple uses the older age.
    birth_year: Mapped[int | None] = mapped_column(nullable=True)
    partner_birth_year: Mapped[int | None] = mapped_column(nullable=True)
    retirement_age: Mapped[int] = mapped_column(default=65, nullable=False)
    risk_tolerance: Mapped[str] = mapped_column(String(20), default="moderate", nullable=False)
    dependents: Mapped[int] = mapped_column(default=0, nullable=False)
    annual_income_override: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    essential_monthly_override: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    # Months of essential spending to keep in checking for bill timing.
    checking_buffer_months: Mapped[float] = mapped_column(
        Numeric(4, 1), default=1.0, nullable=False
    )
    # Emergency fund target in months of essential spending. Overrides the
    # separate cash-reserve policy when set, because it is the advisor's input.
    target_emergency_months: Mapped[float] = mapped_column(
        Numeric(4, 1), default=6.0, nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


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
    # When true, the previous month's unspent amount is added to this month's ceiling.
    rollover: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class FundLabel(Base):
    """The household's own name for one accounting sleeve.

    Retained for import/export and API compatibility. The account-level
    allocation plan does not use these labels: it targets checking, savings,
    a taxable index, and retirement accounts, so no fund name reaches the
    plan. Nothing here suggests, ranks, or compares funds.
    """

    __tablename__ = "fund_label"
    __table_args__ = (UniqueConstraint("household_id", "asset_class", name="uq_fund_label_sleeve"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    asset_class: Mapped[str] = mapped_column(String(30), nullable=False)
    label: Mapped[str] = mapped_column(String(40), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TriageDismissal(Base):
    """An inbox item the household decided needs no action (e.g. "not a duplicate").

    Keyed by the deterministic item id so computing the inbox again keeps the
    decision without storing a second copy of the inbox itself.
    """

    __tablename__ = "triage_dismissal"
    __table_args__ = (
        UniqueConstraint("household_id", "item_key", name="uq_triage_dismissal_household_item"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    item_key: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxBreakDismissal(Base):
    """A catalog item the household marked "not applicable".

    Stored per household so the dismissed item stays out of the advisor list
    across devices and sessions; deleting the row restores it.
    """

    __tablename__ = "tax_break_dismissal"
    __table_args__ = (
        UniqueConstraint("household_id", "slug", name="uq_tax_break_dismissal_household_slug"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
