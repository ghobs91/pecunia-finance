"""Investment securities, holding snapshots, and investment transactions."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.accounts import FinancialAccount


class InvestmentSecurity(Base):
    __tablename__ = "investment_security"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    ticker: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    cusip: Mapped[str | None] = mapped_column(String(12), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(30), default="other", nullable=False)
    security_type: Mapped[str | None] = mapped_column(String(60), nullable=True)  # etf, mf, stock, ...
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InvestmentHoldingSnapshot(Base):
    __tablename__ = "investment_holding_snapshot"
    __table_args__ = (
        UniqueConstraint("account_id", "security_id", "as_of_date", name="uq_holding_account_sec_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("financial_account.id", ondelete="CASCADE"), index=True
    )
    security_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("investment_security.id", ondelete="CASCADE"), index=True
    )
    as_of_date: Mapped[date] = mapped_column(Date, index=True)
    quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    price: Mapped[float | None] = mapped_column(Numeric(18, 6), nullable=True)
    market_value: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    source: Mapped[str] = mapped_column(String(30), default="import", nullable=False)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_batch.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    account: Mapped[FinancialAccount] = relationship()
    security: Mapped[InvestmentSecurity] = relationship()


class InvestmentTransaction(Base):
    __tablename__ = "investment_transaction"
    __table_args__ = (
        Index("ix_invtxn_account_date", "account_id", "trade_date"),
        Index("ix_invtxn_dedupe_hash", "dedupe_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("financial_account.id", ondelete="CASCADE"), index=True
    )
    security_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("investment_security.id", ondelete="SET NULL"), nullable=True
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    settle_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity: Mapped[float | None] = mapped_column(Numeric(18, 6), nullable=True)
    price: Mapped[float | None] = mapped_column(Numeric(18, 6), nullable=True)
    # Signed cash effect on the account: buys negative, sells/dividends positive.
    amount: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    fees: Mapped[float] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    source_transaction_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_batch.id", ondelete="SET NULL"), nullable=True
    )
    dedupe_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    account: Mapped[FinancialAccount] = relationship()
    security: Mapped[InvestmentSecurity | None] = relationship()
