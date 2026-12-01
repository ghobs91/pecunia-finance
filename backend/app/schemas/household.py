"""Household + membership schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class MemberOut(ORMModel):
    id: UUID
    email: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime | None = None
    last_login_at: datetime | None = None


class MemberUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = Field(default=None, pattern="^(owner|member|viewer)$")
    is_active: bool | None = None


class HouseholdOut(BaseModel):
    id: UUID
    name: str
    currency: str
    timezone: str
    member_count: int
    account_count: int
