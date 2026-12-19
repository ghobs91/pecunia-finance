"""Advisor API: profile settings, savings review, allocation plan, and reports.

All numbers come from deterministic analytics. The only thing the local LLM
contributes is the narrative, and the deterministic bundle is always returned
next to it so the UI never depends on the model being available.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import analytics
from app.analytics.base import AnalyticsError
from app.analytics.tax_breaks import load_tax_break_catalog
from app.database import get_db
from app.llm.service import generate_advisor_report
from app.models.entities import User
from app.models.llm import AnalysisReport
from app.models.planning import TaxBreakDismissal
from app.schemas.advisor import (
    AdvisorReportRequest,
    FundLabelUpdate,
    ProfileUpdate,
    TaxBreakPlanRequest,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.fund_labels import (
    LEDGER_CLASSES,
    FundLabelError,
    delete_label,
    list_labels,
    upsert_label,
)
from app.services.household_profile import (
    ProfileValidationError,
    derived_profile,
    get_profile,
    upsert_profile,
)

router = APIRouter(prefix="/advisor", tags=["advisor"])


@router.get("/profile")
def read_profile(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    """The stored profile plus every derived assumption the plan will use."""
    profile = get_profile(db, user.household_id)
    return {
        "profile": None
        if profile is None
        else {
            "birth_year": profile.birth_year,
            "partner_birth_year": profile.partner_birth_year,
            "retirement_age": profile.retirement_age,
            "risk_tolerance": profile.risk_tolerance,
            "dependents": profile.dependents,
            "annual_income_override": (
                None
                if profile.annual_income_override is None
                else float(profile.annual_income_override)
            ),
            "essential_monthly_override": (
                None
                if profile.essential_monthly_override is None
                else float(profile.essential_monthly_override)
            ),
            "checking_buffer_months": float(profile.checking_buffer_months),
            "target_emergency_months": float(profile.target_emergency_months),
            "notes": profile.notes,
        },
        "derived": derived_profile(db, user.household_id),
    }


@router.put("/profile")
def update_profile(
    payload: ProfileUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    try:
        upsert_profile(db, user.household_id, payload.model_dump(exclude_unset=True))
    except ProfileValidationError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return read_profile(db=db, user=user)


@router.get("/savings-opportunities")
def savings_opportunities(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    lookback_months: int = Query(default=12, ge=6, le=24),
) -> dict:
    return analytics.identify_savings_opportunities(
        db, user.household_id, lookback_months=lookback_months
    )


@router.get("/allocation-plan")
def allocation_plan(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    try:
        return analytics.build_allocation_plan(db, user.household_id)
    except AnalyticsError as exc:
        # A missing birth year is a 422 with instructions, not a 500.
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/tax-breaks")
def tax_breaks(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    tax_year: int | None = Query(default=None, ge=2000, le=2100),
) -> dict:
    """Federal tax breaks matched to this household's recorded facts."""
    try:
        return analytics.identify_tax_break_opportunities(db, user.household_id, tax_year=tax_year)
    except (AnalyticsError, ValueError) as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tax-breaks/plan")
def tax_break_plan(
    payload: TaxBreakPlanRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    """Estimate the federal tax saved by a live selection of tax breaks."""
    enforce_csrf(request)
    try:
        return analytics.simulate_tax_plan(
            db,
            user.household_id,
            selected=payload.selected,
            tax_year=payload.tax_year,
        )
    except (AnalyticsError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/tax-breaks/{slug}/dismiss", status_code=204, response_model=None, response_class=Response
)
def dismiss_tax_break(
    slug: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> None:
    """Hide one matched tax break from this household's list."""
    enforce_csrf(request)
    if slug not in load_tax_break_catalog().items:
        raise HTTPException(status_code=404, detail="Unknown tax break")
    existing = db.scalar(
        select(TaxBreakDismissal).where(
            TaxBreakDismissal.household_id == user.household_id,
            TaxBreakDismissal.slug == slug,
        )
    )
    if existing is None:
        db.add(TaxBreakDismissal(household_id=user.household_id, slug=slug))
        db.commit()
    return Response(status_code=204)


@router.delete(
    "/tax-breaks/{slug}/dismiss", status_code=204, response_model=None, response_class=Response
)
def restore_tax_break(
    slug: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> None:
    """Undo a "not applicable" mark for one tax break."""
    enforce_csrf(request)
    existing = db.scalar(
        select(TaxBreakDismissal).where(
            TaxBreakDismissal.household_id == user.household_id,
            TaxBreakDismissal.slug == slug,
        )
    )
    if existing is not None:
        db.delete(existing)
        db.commit()
    return Response(status_code=204)


@router.post("/report")
async def advisor_report(
    payload: AdvisorReportRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    return await generate_advisor_report(
        db, household_id=user.household_id, user=user, focus=payload.focus
    )


@router.get("/reports")
def advisor_reports(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    rows = db.scalars(
        select(AnalysisReport)
        .where(
            AnalysisReport.household_id == user.household_id,
            AnalysisReport.report_type == "advisor",
        )
        .order_by(AnalysisReport.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": str(row.id),
            "title": row.title,
            "date_range": row.date_range,
            "content": row.content,
            "model_name": row.model_name,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.get("/fund-labels")
def read_fund_labels(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    """The household's own names for each sleeve; empty until they add one."""
    rows = list_labels(db, user.household_id)
    return {
        "sleeves": list(LEDGER_CLASSES),
        "labels": {key: {"label": row.label, "notes": row.notes} for key, row in rows.items()},
    }


@router.put("/fund-labels")
def set_fund_label(
    payload: FundLabelUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    try:
        upsert_label(
            db,
            user.household_id,
            asset_class=payload.asset_class,
            label=payload.label,
            notes=payload.notes,
        )
    except FundLabelError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return read_fund_labels(db=db, user=user)


@router.delete("/fund-labels/{asset_class}")
def remove_fund_label(
    asset_class: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    if asset_class not in LEDGER_CLASSES:
        raise HTTPException(status_code=404, detail="Unknown sleeve.")
    if not delete_label(db, user.household_id, asset_class):
        raise HTTPException(status_code=404, detail="No label on that sleeve.")
    return read_fund_labels(db=db, user=user)
