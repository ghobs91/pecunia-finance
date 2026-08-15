"""Account / institution / category / merchant schemas."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    type: str = Field(
        pattern="^(checking|savings|money_market|certificate_of_deposit|credit_card|brokerage|retirement|hsa|loan|mortgage|other_asset|other_liability)$"
    )
    subtype: str | None = Field(default=None, max_length=60)
    institution_id: UUID | None = None
    currency: str = "USD"
    account_number_last4: str | None = Field(default=None, pattern=r"^\d{0,4}$")
    current_balance: float | None = None
    opened_at: date | None = None


class AccountUpdate(BaseModel):
    name: str | None = None
    subtype: str | None = None
    institution_id: UUID | None = None
    account_number_last4: str | None = Field(default=None, pattern=r"^\d{0,4}$")
    current_balance: float | None = None
    is_active: bool | None = None
    exclude_from_reports: bool | None = None
    closed_at: date | None = None
    # External account id from a connector (SimpleFIN/Plaid); null unlinks.
    source_account_id: str | None = Field(default=None, max_length=255)


class AccountOut(ORMModel):
    id: UUID
    household_id: UUID
    institution_id: UUID | None
    name: str
    type: str
    subtype: str | None
    currency: str
    account_number_last4: str | None
    source_account_id: str | None
    current_balance: float | None
    is_active: bool
    exclude_from_reports: bool
    opened_at: date | None
    closed_at: date | None
    masked_number: str = ""
    institution_name: str | None = None


class InstitutionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    website: str | None = None
    connector_type: str = "csv"


class InstitutionOut(ORMModel):
    id: UUID
    name: str
    website: str | None
    connector_type: str
    is_active: bool


class SnapshotCreate(BaseModel):
    account_id: UUID
    as_of_date: date
    balance: float
    source: str = "manual"


class SnapshotOut(ORMModel):
    id: UUID
    account_id: UUID
    as_of_date: date
    balance: float
    source: str
    created_at: datetime


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: UUID | None = None
    kind: str = Field(default="expense", pattern="^(expense|income|transfer|uncategorized)$")
    is_essential: bool = False
    exclude_from_reports: bool = False
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class CategoryUpdate(BaseModel):
    name: str | None = None
    parent_id: UUID | None = None
    kind: str | None = None
    is_essential: bool | None = None
    exclude_from_reports: bool | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class CategoryOut(ORMModel):
    id: UUID
    name: str
    parent_id: UUID | None
    kind: str
    is_essential: bool
    exclude_from_reports: bool
    color: str | None


class MerchantOut(ORMModel):
    id: UUID
    name: str
    default_category_id: UUID | None
    exclude_from_reports: bool
