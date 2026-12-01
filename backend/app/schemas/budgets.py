"""Budgets: request and response models."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class BudgetCreate(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    category_id: UUID | None = None
    amount: float = Field(gt=0, le=10_000_000)
    notes: str | None = None


class BudgetUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    amount: float | None = Field(default=None, gt=0, le=10_000_000)
    is_active: bool | None = None
    notes: str | None = None


class BudgetOut(ORMModel):
    id: UUID
    name: str
    category_id: UUID | None
    category_name: str | None = None
    amount: float
    period: str
    is_active: bool
    notes: str | None
