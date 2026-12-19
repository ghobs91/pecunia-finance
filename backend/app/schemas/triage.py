"""Triage inbox and subscription-tracking schemas."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class TriageActionOut(BaseModel):
    id: str
    label: str
    kind: Literal[
        "navigate", "dismiss", "categorize", "link_refund", "apply_keep", "apply_cancel"
    ]
    route: str | None = None
    endpoint: str | None = None
    method: str | None = None
    payload: dict = Field(default_factory=dict)


class TriageSuggestionOut(BaseModel):
    category_id: UUID | None = None
    category_name: str | None = None
    confidence: float = 0.0
    reason: str


class TriageItemOut(BaseModel):
    key: str
    kind: str
    section: str
    severity: str
    title: str
    detail: str
    amount: float | None = None
    date: str | None = None
    route: str | None = None
    actions: list[TriageActionOut] = Field(default_factory=list)
    suggestion: TriageSuggestionOut | None = None
    evidence: dict = Field(default_factory=dict)


class TriageSectionOut(BaseModel):
    id: str
    label: str
    description: str
    count: int
    items: list[TriageItemOut] = Field(default_factory=list)


class TriageInboxOut(BaseModel):
    generated_at: str
    total: int
    dismissed_count: int
    sections: list[TriageSectionOut] = Field(default_factory=list)


class TriageDismissRequest(BaseModel):
    item_key: str = Field(min_length=1, max_length=255)
    kind: str = Field(min_length=1, max_length=40)


class TriageDismissResponse(BaseModel):
    dismissed: bool
    item_key: str


SubscriptionStatus = Literal["undecided", "keep", "cancel"]


class SubscriptionUpdate(BaseModel):
    triage_status: SubscriptionStatus | None = None
    notes: str | None = None


class SubscriptionOut(ORMModel):
    rule_id: str
    name: str
    merchant_id: str | None = None
    category_id: str | None = None
    frequency: str
    expected_amount: float
    monthly_cost: float
    yearly_cost: float
    triage_status: str
    notes: str | None = None
    charge_count: int = 0
    first_charge_date: str | None = None
    last_charge_date: str | None = None
    next_expected_date: str | None = None
    median_previous_amount: float | None = None
    price_increase: dict | None = None
    price_changes: list[dict] = Field(default_factory=list)
    is_price_increase: bool = False
    is_active: bool = True


class SubscriptionMetrics(BaseModel):
    count: int
    monthly_total: float
    yearly_total: float
    marked_cancel_monthly: float
    marked_keep_count: int
    marked_cancel_count: int
    undecided_count: int
    price_increase_count: int


class SubscriptionOverview(BaseModel):
    as_of: str
    subscriptions: list[SubscriptionOut]
    metrics: SubscriptionMetrics
