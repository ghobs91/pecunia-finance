"""Property CRUD, mortgage linkage, valuation refresh, and RealtyAPI credentials.

Everything here is household-scoped. The RealtyAPI key is write-only: the only
thing a client ever sees are booleans describing what is configured.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import today_utc
from app.database import get_db
from app.logging_conf import get_logger
from app.models.entities import Household, User
from app.models.properties import Property, PropertyValuation
from app.schemas.common import Message
from app.schemas.properties import (
    PropertyCreate,
    PropertyOut,
    PropertyUpdate,
    PropertyValuationOut,
    RealtyCheckOut,
    RealtyConfigIn,
    RealtyConfigOut,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member, require_owner
from app.services.properties import (
    clear_realty_config,
    format_address,
    get_realty_config,
    list_properties,
    property_payload,
    refresh_property,
    save_realty_config,
    upsert_valuation,
    validate_mortgage_account,
)
from app.services.realtyapi import (
    RealtyApiAuthError,
    RealtyApiClient,
    RealtyApiError,
    RealtyConfig,
)

log = get_logger("pecunia.properties.api")
router = APIRouter(tags=["properties"])


def _get_property(db: Session, household_id: uuid.UUID, property_id: uuid.UUID) -> Property:
    prop = db.get(Property, property_id)
    if prop is None or prop.household_id != household_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Property not found")
    return prop


def _realty_config_out(household: Household) -> RealtyConfigOut:
    config = get_realty_config(household)
    return RealtyConfigOut(
        configured=config.has_key,
        api_key_present=config.has_key,
        zillow_base_url=config.zillow_base_url,
        redfin_base_url=config.redfin_base_url,
        usable_for_valuation=config.usable_for_valuation,
    )


def _raise_refresh_error(err: RealtyApiError) -> None:
    if isinstance(err, RealtyApiAuthError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err)) from err
    raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(err)) from err


@router.get("/properties", response_model=list[PropertyOut])
def get_properties(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    return [
        property_payload(db, prop)
        for prop in list_properties(db, user.household_id)
    ]


@router.post("/properties", response_model=PropertyOut, status_code=status.HTTP_201_CREATED)
def create_property(
    payload: PropertyCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    try:
        validate_mortgage_account(db, user.household_id, payload.mortgage_account_id)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err)) from err

    data = payload.model_dump(exclude={"market_value", "refresh"})
    prop = Property(household_id=user.household_id, **data)
    db.add(prop)
    db.flush()

    if payload.market_value is not None:
        upsert_valuation(
            db,
            prop,
            value=payload.market_value,
            source="manual",
            as_of=today_utc(),
        )
    elif payload.refresh:
        # A provider failure must not prevent the user from saving the property.
        try:
            refresh_property(db, prop, commit=False)
        except RealtyApiError as err:
            log.info("property_created_without_valuation", property_id=str(prop.id), reason=type(err).__name__)

    db.commit()
    db.refresh(prop)
    return property_payload(db, prop)


@router.patch("/properties/{property_id}", response_model=PropertyOut)
def update_property(
    property_id: uuid.UUID,
    payload: PropertyUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    prop = _get_property(db, user.household_id, property_id)
    updates = payload.model_dump(exclude_unset=True, exclude={"market_value", "refresh"})

    if "mortgage_account_id" in updates:
        try:
            validate_mortgage_account(
                db,
                user.household_id,
                updates["mortgage_account_id"],
                property_id=prop.id,
            )
        except ValueError as err:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err)) from err

    for field, value in updates.items():
        setattr(prop, field, value)

    if "market_value" in payload.model_fields_set and payload.market_value is not None:
        upsert_valuation(
            db,
            prop,
            value=payload.market_value,
            source="manual",
            as_of=today_utc(),
        )
    elif payload.refresh:
        try:
            refresh_property(db, prop, commit=False)
        except RealtyApiError as err:
            log.info("property_update_without_valuation", property_id=str(prop.id), reason=type(err).__name__)

    db.commit()
    db.refresh(prop)
    return property_payload(db, prop)


@router.delete("/properties/{property_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_property(
    property_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Response:
    enforce_csrf(request)
    prop = _get_property(db, user.household_id, property_id)
    db.delete(prop)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/properties/{property_id}/refresh", response_model=PropertyOut)
def refresh_property_value(
    property_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    prop = _get_property(db, user.household_id, property_id)
    try:
        refresh_property(db, prop)
    except RealtyApiError as err:
        _raise_refresh_error(err)
    db.refresh(prop)
    return property_payload(db, prop)


@router.get("/properties/{property_id}/valuations", response_model=list[PropertyValuationOut])
def get_property_valuations(
    property_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[PropertyValuation]:
    prop = _get_property(db, user.household_id, property_id)
    return list(
        db.scalars(
            select(PropertyValuation)
            .where(PropertyValuation.property_id == prop.id)
            .order_by(PropertyValuation.as_of_date.desc())
        )
    )


# --------------------------------------------------------------------------- #
# RealtyAPI configuration
# --------------------------------------------------------------------------- #


@router.get("/realty/config", response_model=RealtyConfigOut)
def get_realty_settings(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RealtyConfigOut:
    household = db.get(Household, user.household_id)
    if household is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Household not found")
    return _realty_config_out(household)


@router.put("/realty/config", response_model=RealtyConfigOut)
def update_realty_settings(
    payload: RealtyConfigIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> RealtyConfigOut:
    enforce_csrf(request)
    household = db.get(Household, user.household_id)
    if household is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Household not found")

    current = get_realty_config(household).to_dict()
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            current.pop(field, None)
        else:
            current[field] = value.strip()

    config = RealtyConfig(
        api_key=current.get("api_key"),
        zillow_base_url=current.get("zillow_base_url") or RealtyConfig().zillow_base_url,
        redfin_base_url=current.get("redfin_base_url") or RealtyConfig().redfin_base_url,
    )
    try:
        if not config.to_dict():
            clear_realty_config(household)
        else:
            save_realty_config(household, config)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err)) from err
    db.commit()
    db.refresh(household)
    return _realty_config_out(household)


@router.delete("/realty/config", response_model=Message)
def delete_realty_settings(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> Message:
    enforce_csrf(request)
    household = db.get(Household, user.household_id)
    if household is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Household not found")
    clear_realty_config(household)
    db.commit()
    return Message(detail="RealtyAPI key removed")


@router.post("/realty/config/test", response_model=RealtyCheckOut)
def test_realty_settings(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RealtyCheckOut:
    """Probe the stored key against each portal with a cheap request.

    Reports Zillow and Redfin separately so a per-portal outage is not
    mistaken for a bad key.
    """
    household = db.get(Household, user.household_id)
    if household is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Household not found")
    config = get_realty_config(household)
    with RealtyApiClient(config) as client:
        report = client.access_report()
    entries = [entry.to_dict() for entry in report]
    key_ok = all(entry["ok"] for entry in entries) or any(
        entry["ok"] or entry["status_code"] not in (401, 403) for entry in entries
    )
    failed = [entry["provider"] for entry in entries if not entry["ok"]]
    summary = (
        "RealtyAPI key works and both portals responded."
        if key_ok and not failed
        else (
            "RealtyAPI key works, but these portals did not respond: "
            + ", ".join(failed)
            + ". Manual values still work."
            if key_ok
            else "RealtyAPI rejected the stored key."
        )
    )
    return RealtyCheckOut(key_ok=key_ok, providers=entries, summary=summary)


__all__ = ["router"]
