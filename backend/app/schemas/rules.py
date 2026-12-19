"""Categorization rules and merchant management schemas."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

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


class MerchantAccountSummary(BaseModel):
    """Where a merchant's transactions came from, inside the requested window."""

    id: UUID
    name: str
    transaction_count: int = 0
    total: float = 0.0


class MerchantDescriptorSummary(BaseModel):
    """The statement text behind the merchant name (what the bank actually said)."""

    text: str
    transaction_count: int = 0
    last_seen: date | None = None


class MerchantDetailOut(MerchantOut):
    """Everything the merchant sheet needs beyond the management row."""

    first_seen: date | None = None
    last_seen: date | None = None
    period_transactions: int = 0
    period_total: float = 0.0
    uncategorized_transactions: int = 0
    accounts: list[MerchantAccountSummary] = Field(default_factory=list)
    descriptors: list[MerchantDescriptorSummary] = Field(default_factory=list)


class MerchantCategorizeRequest(BaseModel):
    """Set a merchant's default category, optionally fixing its past transactions."""

    category_id: UUID | None = None
    apply_existing: bool = False
    start_date: date | None = None
    end_date: date | None = None


class MerchantCategorizeResponse(BaseModel):
    merchant: MerchantOut
    updated_transactions: int = 0
    skipped_transactions: int = 0


class MerchantAssignment(BaseModel):
    """One wizard decision: this merchant (or payee) belongs to this category."""

    merchant_id: UUID | None = None
    payee: str | None = None
    category_id: UUID | None = None

    @model_validator(mode="after")
    def _one_target(self) -> "MerchantAssignment":
        if (self.merchant_id is None) == (self.payee is None):
            raise ValueError("Provide exactly one of merchant_id or payee")
        return self


class MerchantBulkCategorizeRequest(BaseModel):
    """Several wizard decisions saved in one request."""

    assignments: list[MerchantAssignment] = Field(min_length=1, max_length=500)
    apply_existing: bool = True
    start_date: date | None = None
    end_date: date | None = None


class MerchantAssignmentResult(BaseModel):
    merchant_id: UUID | None = None
    payee: str | None = None
    updated_transactions: int = 0
    skipped_transactions: int = 0


class MerchantBulkCategorizeResponse(BaseModel):
    merchants_updated: int = 0
    updated_transactions: int = 0
    skipped_transactions: int = 0
    results: list[MerchantAssignmentResult] = Field(default_factory=list)


class RuleTranslateRequest(BaseModel):
    description: str = Field(min_length=3, max_length=500)
    category_id: UUID | None = None


class RuleTranslateResponse(BaseModel):
    description: str
    pattern: str
    rationale: str
    confidence: float
    matches: int
    category_id: UUID | None = None
    category_name: str | None = None
    examples: list[RulePreviewExample] = Field(default_factory=list)
