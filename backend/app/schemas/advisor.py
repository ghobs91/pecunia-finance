"""Schemas for the advisor settings and report requests."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ProfileUpdate(BaseModel):
    """Every field is optional so a partial update never wipes the rest."""

    model_config = ConfigDict(extra="forbid")

    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    partner_birth_year: int | None = Field(default=None, ge=1900, le=2100)
    retirement_age: int | None = Field(default=None, ge=40, le=90)
    risk_tolerance: Literal["conservative", "moderate", "aggressive"] | None = None
    dependents: int | None = Field(default=None, ge=0, le=20)
    annual_income_override: float | None = Field(default=None, ge=0)
    essential_monthly_override: float | None = Field(default=None, ge=0)
    checking_buffer_months: float | None = Field(default=None, ge=0, le=24)
    target_emergency_months: float | None = Field(default=None, ge=0, le=36)
    notes: str | None = Field(default=None, max_length=4000)


class AdvisorReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    focus: Literal["spending", "allocation", "tax", "both", "all"] = "both"


class TaxBreakPlanRequest(BaseModel):
    """The tax breaks the household wants included in the live estimate."""

    model_config = ConfigDict(extra="forbid")

    selected: list[str] = Field(default_factory=list, max_length=40)
    tax_year: int | None = Field(default=None, ge=2000, le=2100)


SleeveName = Literal["us_equity", "intl_equity", "bonds", "cash"]


class FundLabelUpdate(BaseModel):
    """A household's own ticker or name for one accounting sleeve."""

    model_config = ConfigDict(extra="forbid")

    asset_class: SleeveName
    label: str = Field(min_length=1, max_length=40)
    notes: str | None = Field(default=None, max_length=500)
