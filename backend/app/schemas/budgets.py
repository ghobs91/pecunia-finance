"""Budgets: request and response models."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class BudgetCreate(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    category_id: UUID | None = None
    amount: float = Field(gt=0, le=10_000_000)
    rollover: bool = False
    notes: str | None = None


class BudgetUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    amount: float | None = Field(default=None, gt=0, le=10_000_000)
    is_active: bool | None = None
    rollover: bool | None = None
    notes: str | None = None


class BudgetOut(ORMModel):
    id: UUID
    name: str
    category_id: UUID | None
    category_name: str | None = None
    amount: float
    period: str
    is_active: bool
    rollover: bool = False
    notes: str | None


class BudgetTemplateItem(BaseModel):
    category_id: UUID
    category_name: str
    amount: float
    basis: str


class BudgetTemplateOut(BaseModel):
    id: str
    name: str
    description: str
    total: float
    items: list[BudgetTemplateItem] = Field(default_factory=list)


class BudgetTemplateApplyResponse(BaseModel):
    template_id: str
    created: list[BudgetOut] = Field(default_factory=list)
    skipped: list[dict] = Field(default_factory=list)


class BudgetSuggestionOut(BaseModel):
    category_id: UUID
    category_name: str
    average_monthly: float
    suggested_amount: float
    months_considered: int


class BudgetRebalanceRequest(BaseModel):
    from_budget_id: UUID
    amount: float = Field(gt=0)


class BudgetRebalanceResponse(BaseModel):
    moved: float
    from_budget: BudgetOut
    to_budget: BudgetOut
    status: dict
