"""Schemas for the recurring-rule confirmation flow."""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel

Frequency = Literal["weekly", "biweekly", "monthly", "quarterly", "annually"]


class RecurringRuleCreate(BaseModel):
    """Confirms a detected candidate (or a hand-built rule)."""

    account_id: uuid.UUID | None = None
    merchant_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=160)
    expected_amount: float | None = None
    frequency: Frequency | None = None
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    category_id: uuid.UUID | None = None
    amount_tolerance: float | None = Field(default=None, ge=0)


class RecurringRuleUpdate(BaseModel):
    expected_amount: float | None = None
    next_expected_date: date | None = None
    frequency: Frequency | None = None
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    category_id: uuid.UUID | None = None
    amount_tolerance: float | None = Field(default=None, ge=0)
    is_active: bool | None = None


class RecurringRuleOut(ORMModel):
    id: uuid.UUID
    account_id: uuid.UUID | None
    account_name: str | None = None
    merchant_id: uuid.UUID | None
    category_id: uuid.UUID | None
    category_name: str | None = None
    description_pattern: str | None
    expected_amount: float | None
    amount_tolerance: float
    frequency: str
    day_of_month: int | None
    confidence: float
    last_matched_date: date | None
    next_expected_date: date | None
    is_active: bool
    source: str
    status: str | None = None


class RecurringCandidateOut(BaseModel):
    account_id: uuid.UUID | None
    merchant_id: uuid.UUID | None
    name: str
    distinct_months: int
    transaction_count: int
    average_amount: float | None
    last_date: date | None
    suggested_frequency: str | None = None
    latest_transactions: list[dict] = Field(default_factory=list)


class RecurringOverview(BaseModel):
    candidates: list[RecurringCandidateOut]
    rules: list[RecurringRuleOut]
    dismissed_count: int = 0


class DismissRequest(BaseModel):
    account_id: uuid.UUID | None = None
    merchant_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=160)
