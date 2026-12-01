"""Categorization rules and merchant management schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class RuleCreate(BaseModel):
    description_pattern: str = Field(min_length=1, max_length=200)
    category_id: UUID
    priority: int = Field(default=100, ge=0, le=10000)
    is_active: bool = True
    merchant_id: UUID | None = None


class RuleUpdate(BaseModel):
    description_pattern: str | None = Field(default=None, min_length=1, max_length=200)
    category_id: UUID | None = None
    priority: int | None = Field(default=None, ge=0, le=10000)
    is_active: bool | None = None
    merchant_id: UUID | None = None


class RuleOut(ORMModel):
    id: UUID
    household_id: UUID
    merchant_id: UUID | None = None
    description_pattern: str | None = None
    category_id: UUID
    priority: int
    is_active: bool
    created_at: datetime | None = None
    # Computed for the UI.
    category_name: str | None = None
    match_count: int = 0


class RuleApplyRequest(BaseModel):
    dry_run: bool = False
    overwrite: bool = False
    rule_ids: list[UUID] | None = None


class RuleApplySample(BaseModel):
    transaction_id: str
    posted_date: str
    payee: str | None = None
    amount: float
    category: str
    rule: str | None = None


class RuleApplyResponse(BaseModel):
    evaluated: int
    matched: int
    dry_run: bool
    sample: list[RuleApplySample] = Field(default_factory=list)
    per_rule: dict[str, int] = Field(default_factory=dict)


class RulePreviewExample(BaseModel):
    transaction_id: str
    posted_date: str
    payee: str
    amount: float
    category_id: str | None = None


class RulePreviewResponse(BaseModel):
    pattern: str
    matches: int
    examples: list[RulePreviewExample] = Field(default_factory=list)


class MerchantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    default_category_id: UUID | None = None
    exclude_from_reports: bool = False


class MerchantUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    default_category_id: UUID | None = None
    exclude_from_reports: bool | None = None


class MerchantOut(ORMModel):
    id: UUID
    name: str
    default_category_id: UUID | None = None
    exclude_from_reports: bool = False
    # Computed for the management table.
    category_name: str | None = None
    transaction_count: int = 0
