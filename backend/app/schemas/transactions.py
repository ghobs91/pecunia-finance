"""Transaction, import, and planning schemas."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class TransactionOut(ORMModel):
    id: UUID
    account_id: UUID
    posted_date: date
    authorized_date: date | None
    amount: float
    currency: str
    merchant_id: UUID | None
    merchant_name: str | None = None
    payee: str | None
    original_description: str | None
    category_id: UUID | None
    category_name: str | None = None
    category_source: str
    split_count: int = 0
    is_transfer: bool
    status: str
    is_recurring: bool
    source_transaction_id: str | None
    refund_of_id: UUID | None = None
    refund_of_payee: str | None = None
    refund_of_date: date | None = None
    refund_of_amount: float | None = None
    import_batch_id: UUID | None
    notes: str | None


class TransactionUpdate(BaseModel):
    category_id: UUID | None = None  # null clears the category
    is_transfer: bool | None = None
    notes: str | None = None
    merchant_id: UUID | None = None
    # When set, links this incoming transaction as a refund of that expense;
    # when explicitly null, clears an existing refund link.
    refund_of_id: UUID | None = None


class RefundLinkRequest(BaseModel):
    expense_id: UUID


class RefundCandidateOut(BaseModel):
    id: UUID
    posted_date: date
    payee: str | None = None
    merchant_name: str | None = None
    amount: float
    category_name: str | None = None


class BulkCategoryRequest(BaseModel):
    transaction_ids: list[UUID] = Field(min_length=1, max_length=500)
    category_id: UUID | None = None


class BulkCategoryResponse(BaseModel):
    updated: int
    category_id: UUID | None = None


class TransactionListParams(BaseModel):
    start_date: date | None = None
    end_date: date | None = None
    account_id: UUID | None = None
    category_id: UUID | None = None
    merchant_id: UUID | None = None
    include_transfers: bool = False
    limit: int = Field(default=200, ge=1, le=2000)
    offset: int = Field(default=0, ge=0)


class SplitCreate(BaseModel):
    category_id: UUID | None = None
    amount: float
    notes: str | None = None


# ---- Imports ---------------------------------------------------------------

class ImportPreviewRequest(BaseModel):
    headers: list[str]
    rows: list[dict[str, str]] = Field(default_factory=list, max_length=2000)
    config: dict
    file_name: str | None = None


class ImportCommitRequest(BaseModel):
    # Preferred: commit the file the server already holds. `rows` stays for
    # PDF statements, whose extraction has no column mapping to re-run.
    session_token: str | None = None
    rows: list[dict[str, str]] = Field(default_factory=list, max_length=20000)
    config: dict
    file_name: str | None = None


class ImportMappingCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    config: dict
    mapping_id: UUID | None = None


class ImportMappingOut(ORMModel):
    id: UUID
    name: str
    institution_id: UUID | None
    account_id: UUID | None
    config: dict
    is_default: bool


class ImportBatchOut(ORMModel):
    id: UUID
    source_type: str
    file_name: str | None
    account_id: UUID | None
    status: str
    rows_total: int
    rows_imported: int
    rows_duplicate: int
    rows_probable: int = 0
    rows_updated: int = 0
    rows_error: int
    created_at: datetime
    completed_at: datetime | None


# ---- Planning --------------------------------------------------------------

class GoalCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    goal_type: str = "custom"
    target_amount: float | None = None
    target_date: date | None = None
    account_id: UUID | None = None
    notes: str | None = None
    status: str = "active"


class GoalOut(ORMModel):
    id: UUID
    name: str
    goal_type: str
    target_amount: float | None
    target_date: date | None
    account_id: UUID | None = None
    account_name: str | None = None
    notes: str | None
    status: str


class PolicyUpdate(BaseModel):
    target_months: float = Field(ge=0, le=60)
    included_account_types: list[str] = Field(default_factory=list)
    brokerage_cash_fraction: float = Field(default=0.0, ge=0.0, le=1.0)
    notes: str | None = None


class PolicyOut(ORMModel):
    id: UUID
    target_months: float
    included_account_types: list[str]
    brokerage_cash_fraction: float
    notes: str | None


class AllocationTargetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    asset_class: str = Field(pattern="^(us_equity|intl_equity|bonds|cash|real_estate|crypto|other)$")
    target_percent: float = Field(ge=0.0, le=1.0)
    is_active: bool = True


class AllocationTargetOut(ORMModel):
    id: UUID
    name: str
    asset_class: str
    target_percent: float
    is_active: bool


class ScenarioRequest(BaseModel):
    """Cash-planning scenario: user-adjustable assumptions."""
    emergency_fund_months: float | None = Field(default=None, ge=0, le=60)
    expected_monthly_income: float | None = Field(default=None, ge=0)
    planned_large_expense: float | None = Field(default=0.0, ge=0)
    planned_large_expense_date: date | None = None
    savings_goal: float | None = Field(default=None, ge=0)


# ---- LLM -------------------------------------------------------------------

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: UUID | None = None
    # Structured screen context supplied by the UI; never trusted as instructions.
    context: dict | None = None


class RefundLinkRequest(BaseModel):
    expense_id: UUID


class RefundCandidateOut(BaseModel):
    id: UUID
    posted_date: date
    payee: str | None = None
    merchant_name: str | None = None
    amount: float
    category_name: str | None = None


class ConversationOut(ORMModel):
    id: UUID
    title: str | None
    model: str | None
    created_at: datetime
    updated_at: datetime


class MessageOut(ORMModel):
    id: UUID
    conversation_id: UUID
    role: str
    content: str
    tool_calls: list | None
    created_at: datetime
