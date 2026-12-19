"""Account / institution / category / merchant schemas."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMModel


def _clean_name(value: str | None) -> str | None:
    """Reject a blank/whitespace-only name instead of storing it as-is."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("name cannot be blank")
    return cleaned


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    type: str = Field(
        pattern="^(checking|savings|money_market|certificate_of_deposit|credit_card|brokerage|retirement|hsa|education_savings|loan|mortgage|other_asset|other_liability)$"
    )
    subtype: str | None = Field(default=None, max_length=60)
    institution_id: UUID | None = None
    currency: str = "USD"
    account_number_last4: str | None = Field(default=None, pattern=r"^\d{0,4}$")
    current_balance: float | None = None
    opened_at: date | None = None


class AccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    type: str | None = Field(
        default=None,
        pattern="^(checking|savings|money_market|certificate_of_deposit|credit_card|brokerage|retirement|hsa|education_savings|loan|mortgage|other_asset|other_liability)$",
    )
    subtype: str | None = None
    institution_id: UUID | None = None
    account_number_last4: str | None = Field(default=None, pattern=r"^\d{0,4}$")
    current_balance: float | None = None
    is_active: bool | None = None
    exclude_from_reports: bool | None = None
    closed_at: date | None = None
    # External account id from a connector (SimpleFIN/Plaid); null unlinks.
    source_account_id: str | None = Field(default=None, max_length=255)

    _clean_account_name = field_validator("name")(_clean_name)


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

    _clean_institution_name = field_validator("name")(_clean_name)


class InstitutionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    website: str | None = None
    is_active: bool | None = None

    _clean_institution_update_name = field_validator("name")(_clean_name)


class InstitutionOut(ORMModel):
    id: UUID
    name: str
    website: str | None
    connector_type: str
    # Set for banks discovered by a multi-institution connector; null for the
    # connection that holds credentials.
    parent_institution_id: UUID | None = None
    is_active: bool


class SnapshotCreate(BaseModel):
    account_id: UUID
    as_of_date: date
    balance: float
    source: str = "manual"


class SnapshotBackfillRequest(BaseModel):
    """Window for rebuilding daily snapshots from transactions."""

    start: date | None = None
    end: date | None = None
    days: int = Field(default=365, ge=1, le=3650)


class SnapshotBackfillResponse(BaseModel):
    accounts: int
    created: int
    skipped: int
    start: date
    end: date
    bases: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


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
