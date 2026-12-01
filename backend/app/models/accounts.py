"""Institutions, financial accounts, and balance snapshots."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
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
from app.models.enums import LIABILITY_ACCOUNT_TYPES, AccountType

if TYPE_CHECKING:
    from app.models.transactions import Transaction


class Institution(Base):
    __tablename__ = "institution"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160))
    website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Which connector feeds this institution (csv == manual uploads).
    connector_type: Mapped[str] = mapped_column(String(40), default="csv", nullable=False)
    # Encrypted JSON blob for connector credentials/tokens (Fernet). Empty when unused.
    connector_config_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A multi-institution connector (SimpleFIN) stores its credentials on one
    # connection institution. The banks it reports are separate institutions
    # that point back here; only the parent is synced and holds credentials.
    parent_institution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("institution.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    accounts: Mapped[list[FinancialAccount]] = relationship(back_populates="institution")


class FinancialAccount(Base):
    __tablename__ = "financial_account"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    institution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("institution.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(160))
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    subtype: Mapped[str | None] = mapped_column(String(60), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    # Masked identifier for display, e.g. "1234" -> "•••1234".
    account_number_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    # External account identifier from a connector (e.g. SimpleFIN account id).
    source_account_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # Latest known balance (sign convention: liabilities negative).
    current_balance: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    exclude_from_reports: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    opened_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    closed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    institution: Mapped[Institution | None] = relationship(back_populates="accounts")
    transactions: Mapped[list[Transaction]] = relationship(back_populates="account")

    @property
    def is_liability(self) -> bool:
        return AccountType(self.type) in LIABILITY_ACCOUNT_TYPES


class AccountBalanceSnapshot(Base):
    __tablename__ = "account_balance_snapshot"
    __table_args__ = (UniqueConstraint("account_id", "as_of_date", name="uq_balance_account_date"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("financial_account.id", ondelete="CASCADE"), index=True
    )
    as_of_date: Mapped[date] = mapped_column(Date, index=True)
    # Signed: positive for assets, negative for liabilities.
    balance: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_batch.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    account: Mapped[FinancialAccount] = relationship()


Index("ix_balance_account_date", AccountBalanceSnapshot.account_id, AccountBalanceSnapshot.as_of_date)
