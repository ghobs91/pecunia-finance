"""Pydantic schemas shared across routes."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DateRange(BaseModel):
    preset: str | None = Field(
        default=None,
        description="One of: this_month, last_month, last_3_months, ytd, last_12_months",
    )
    start: date | None = None
    end: date | None = None


class UserOut(ORMModel):
    id: UUID
    email: str
    display_name: str
    role: str
    household_id: UUID
    last_login_at: datetime | None = None


class Message(BaseModel):
    detail: str
