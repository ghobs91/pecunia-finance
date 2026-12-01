"""Property records: valuation lookup, mortgage linkage, and equity maths.

Equity is always *market value − outstanding mortgage balance*. The mortgage is
a normal liability account, so its balance is stored negative; callers here see
the magnitude.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import latest_snapshot_for_accounts, money, today_utc
from app.logging_conf import get_logger
from app.models.accounts import FinancialAccount
from app.models.entities import Household
from app.models.properties import Property, PropertyValuation
from app.services.realtyapi import (
    MarketValue,
    RealtyApiAuthError,
    RealtyApiClient,
    RealtyApiError,
    RealtyConfig,
)
from app.security.encryption import decrypt_json, encrypt_json

log = get_logger("pecunia.properties")

MORTGAGE_ACCOUNT_TYPES = {"loan", "mortgage"}
MAX_ERROR_CHARS = 500


def format_address(prop: Property) -> str:
    parts = [
        prop.address_line1,
        prop.address_line2,
        prop.city,
        f"{prop.state} {prop.postal_code}".strip(),
    ]
    return ", ".join(part for part in parts if part)


# --------------------------------------------------------------------------- #
# RealtyAPI credentials (household level)
# --------------------------------------------------------------------------- #


def get_realty_config(household: Household) -> RealtyConfig:
    if not household.realty_config_encrypted:
        return RealtyConfig()
    try:
        stored = decrypt_json(household.realty_config_encrypted)
    except Exception:  # noqa: BLE001 - unreadable secret must not break the page
        log.warning("realty_config_unreadable", household_id=str(household.id))
        return RealtyConfig()
    return RealtyConfig(
        api_key=stored.get("api_key"),
        zillow_base_url=stored.get("zillow_base_url") or RealtyConfig().zillow_base_url,
        redfin_base_url=stored.get("redfin_base_url") or RealtyConfig().redfin_base_url,
    )


def save_realty_config(household: Household, config: RealtyConfig) -> None:
    household.realty_config_encrypted = encrypt_json(config.to_dict())


def clear_realty_config(household: Household) -> None:
    household.realty_config_encrypted = None


# --------------------------------------------------------------------------- #
# Valuation helpers
# --------------------------------------------------------------------------- #


def latest_valuation(
    db: Session, property_id: uuid.UUID, *, as_of: date | None = None
) -> PropertyValuation | None:
    stmt = select(PropertyValuation).where(PropertyValuation.property_id == property_id)
    if as_of is not None:
        stmt = stmt.where(PropertyValuation.as_of_date <= as_of)
    return db.scalars(stmt.order_by(PropertyValuation.as_of_date.desc()).limit(1)).first()


def upsert_valuation(
    db: Session,
    prop: Property,
    *,
    value: float | Decimal,
    source: str,
    as_of: date,
) -> PropertyValuation:
    existing = db.scalars(
        select(PropertyValuation).where(
            PropertyValuation.property_id == prop.id,
            PropertyValuation.as_of_date == as_of,
        )
    ).first()
    amount = Decimal(str(value))
    if existing is None:
        existing = PropertyValuation(
            property_id=prop.id,
            as_of_date=as_of,
            market_value=amount,
            source=source,
        )
        db.add(existing)
    else:
        existing.market_value = amount
        existing.source = source
    prop.market_value = amount
    prop.market_value_source = source
    prop.market_value_as_of = as_of
    prop.last_synced_at = datetime.now(UTC)
    prop.last_sync_error = None
    db.flush()
    return existing


def recorded_valuation(
    db: Session, prop: Property, *, as_of: date | None = None
) -> tuple[float | None, str | None, date | None]:
    """Best value on/before ``as_of``. Falls back to the cached field when the
    cached value is already dated on/before the point we are asking about."""
    valuation = latest_valuation(db, prop.id, as_of=as_of)
    if valuation is not None:
        return float(valuation.market_value), valuation.source, valuation.as_of_date
    if (
        prop.market_value is not None
        and (as_of is None or prop.market_value_as_of is None or prop.market_value_as_of <= as_of)
    ):
        return float(prop.market_value), prop.market_value_source, prop.market_value_as_of
    return None, None, None


def mortgage_balance(
    db: Session, account_id: uuid.UUID | None, *, as_of: date | None = None
) -> float | None:
    """Outstanding mortgage balance as a positive number, or None if unknown."""
    if account_id is None:
        return None
    account = db.get(FinancialAccount, account_id)
    if account is None:
        return None
    as_of_date = as_of or today_utc()
    snapshots = latest_snapshot_for_accounts(db, [account_id], as_of_date)
    balance = snapshots.get(str(account_id))
    if balance is None:
        if account.current_balance is not None and as_of_date >= today_utc():
            balance = float(account.current_balance)
        else:
            return None
    return abs(float(balance))


def property_equity(
    db: Session, prop: Property, *, as_of: date | None = None
) -> tuple[float | None, float | None, float | None]:
    value, _source, _dated = recorded_valuation(db, prop, as_of=as_of)
    balance = mortgage_balance(db, prop.mortgage_account_id, as_of=as_of)
    equity = None if value is None else money(value - (balance or 0.0))
    return value, balance, equity


def property_payload(db: Session, prop: Property, *, as_of: date | None = None) -> dict:
    value, balance, equity = property_equity(db, prop, as_of=as_of)
    account = db.get(FinancialAccount, prop.mortgage_account_id) if prop.mortgage_account_id else None
    return {
        "id": prop.id,
        "name": prop.name,
        "address": format_address(prop),
        "address_line1": prop.address_line1,
        "address_line2": prop.address_line2,
        "city": prop.city,
        "state": prop.state,
        "postal_code": prop.postal_code,
        "country": prop.country,
        "apn": prop.apn,
        "latitude": float(prop.latitude) if prop.latitude is not None else None,
        "longitude": float(prop.longitude) if prop.longitude is not None else None,
        "market_value": value,
        "market_value_source": prop.market_value_source
        if value is not None
        else None,
        "market_value_as_of": prop.market_value_as_of,
        "mortgage_account_id": prop.mortgage_account_id,
        "mortgage_account_name": account.name if account else None,
        "mortgage_balance": balance,
        "equity": equity,
        "last_synced_at": prop.last_synced_at,
        "last_sync_error": prop.last_sync_error,
        "created_at": prop.created_at,
        "updated_at": prop.updated_at,
    }


def list_properties(db: Session, household_id: uuid.UUID) -> list[Property]:
    return list(
        db.scalars(
            select(Property)
            .where(Property.household_id == household_id)
            .order_by(Property.created_at)
        )
    )


def validate_mortgage_account(
    db: Session, household_id: uuid.UUID, account_id: uuid.UUID | None, *, property_id: uuid.UUID | None = None
) -> FinancialAccount | None:
    if account_id is None:
        return None
    account = db.get(FinancialAccount, account_id)
    if account is None or account.household_id != household_id:
        raise ValueError("The selected mortgage account was not found.")
    if account.type not in MORTGAGE_ACCOUNT_TYPES:
        raise ValueError("The mortgage account must be a loan or mortgage account.")
    linked = db.scalars(
        select(Property).where(
            Property.household_id == household_id,
            Property.mortgage_account_id == account_id,
        )
    ).all()
    if any(prop.id != property_id for prop in linked):
        raise ValueError("That account is already linked as the mortgage on another property.")
    return account


# --------------------------------------------------------------------------- #
# Provider refresh
# --------------------------------------------------------------------------- #


def _sync_error_text(err: Exception) -> str:
    return str(err)[:MAX_ERROR_CHARS]


def refresh_property(
    db: Session,
    prop: Property,
    *,
    client: RealtyApiClient | None = None,
    commit: bool = True,
) -> Property:
    """Fetch a market value and record it. Provider failures are captured on the
    row (and re-raised) so the UI can show the last successful value."""
    household = db.get(Household, prop.household_id)
    if household is None:
        raise RealtyApiError("The household for this property no longer exists.")
    config = get_realty_config(household)
    own_client = client is None
    active = client or RealtyApiClient(config)
    try:
        result: MarketValue = active.market_value(
            address=format_address(prop),
            apn=prop.apn,
        )
        upsert_valuation(db, prop, value=result.value, source=result.source, as_of=result.as_of)
        log.info(
            "property_valuation_refreshed",
            property_id=str(prop.id),
            source=result.source,
            as_of=result.as_of.isoformat(),
        )
    except RealtyApiError as err:
        prop.last_sync_error = _sync_error_text(err)
        db.flush()
        if commit:
            db.commit()
        raise
    except Exception as err:  # noqa: BLE001 - never leak a stack trace into the row
        prop.last_sync_error = "Unexpected error while refreshing the market value."
        db.flush()
        if commit:
            db.commit()
        log.warning("property_refresh_failed", property_id=str(prop.id), error=str(err))
        raise RealtyApiError(prop.last_sync_error) from err
    finally:
        if own_client:
            active.close()

    if commit:
        db.commit()
        db.refresh(prop)
    return prop


def refresh_household_properties(db: Session, household_id: uuid.UUID) -> dict:
    household = db.get(Household, household_id)
    if household is None:
        return {"refreshed": 0, "failed": 0}
    config = get_realty_config(household)
    properties = list_properties(db, household_id)
    if not config.usable_for_valuation or not properties:
        return {"refreshed": 0, "failed": 0, "skipped": len(properties)}
    refreshed = failed = 0
    with RealtyApiClient(config) as client:
        for prop in properties:
            try:
                refresh_property(db, prop, client=client, commit=False)
                refreshed += 1
            except RealtyApiError:
                failed += 1
    db.commit()
    return {"refreshed": refreshed, "failed": failed}


__all__ = [
    "MORTGAGE_ACCOUNT_TYPES",
    "RealtyApiAuthError",
    "clear_realty_config",
    "format_address",
    "get_realty_config",
    "latest_valuation",
    "list_properties",
    "mortgage_balance",
    "property_equity",
    "property_payload",
    "recorded_valuation",
    "refresh_household_properties",
    "refresh_property",
    "save_realty_config",
    "upsert_valuation",
    "validate_mortgage_account",
]
