"""Household-chosen labels for asset-class sleeves.

Retained for import/export and API compatibility. The account-level allocation
plan does not read these labels, so they never change its target. Nothing here
ranks, suggests, or compares funds; a label is the household's own annotation.
"""

from __future__ import annotations

import uuid

from app.models.planning import FundLabel
from sqlalchemy import select
from sqlalchemy.orm import Session

# The four accounting classes exposed by the label API. The account-level
# allocation plan does not use them.
LEDGER_CLASSES = ("us_equity", "intl_equity", "bonds", "cash")
LABEL_MAX_LENGTH = 40
NOTES_MAX_LENGTH = 500


class FundLabelError(ValueError):
    """A label is invalid: wrong sleeve, empty text, or too long."""


def _clean(value: str | None, *, limit: int) -> str:
    text = " ".join((value or "").split())
    if not text:
        raise FundLabelError("A label cannot be empty.")
    if len(text) > limit:
        raise FundLabelError(f"Keep it under {limit} characters.")
    return text


def list_labels(db: Session, household_id: uuid.UUID) -> dict[str, FundLabel]:
    rows = db.scalars(select(FundLabel).where(FundLabel.household_id == household_id)).all()
    return {row.asset_class: row for row in rows}


def label_map(db: Session, household_id: uuid.UUID) -> dict[str, str]:
    """Sleeve -> label, in the shape the plan payload exposes."""
    return {
        key: row.label
        for key, row in list_labels(db, household_id).items()
        if key in LEDGER_CLASSES
    }


def upsert_label(
    db: Session,
    household_id: uuid.UUID,
    *,
    asset_class: str,
    label: str | None,
    notes: str | None = None,
    commit: bool = True,
) -> FundLabel:
    if asset_class not in LEDGER_CLASSES:
        raise FundLabelError(
            f"Unknown sleeve '{asset_class}'. Choose one of: {', '.join(LEDGER_CLASSES)}."
        )
    clean = _clean(label, limit=LABEL_MAX_LENGTH)
    clean_notes = " ".join((notes or "").split()) or None
    if clean_notes and len(clean_notes) > NOTES_MAX_LENGTH:
        raise FundLabelError(f"Keep notes under {NOTES_MAX_LENGTH} characters.")

    row = db.scalar(
        select(FundLabel).where(
            FundLabel.household_id == household_id, FundLabel.asset_class == asset_class
        )
    )
    if row is None:
        row = FundLabel(household_id=household_id, asset_class=asset_class, label=clean)
        db.add(row)
    row.label = clean
    row.notes = clean_notes
    if commit:
        db.commit()
        db.refresh(row)
    return row


def delete_label(
    db: Session, household_id: uuid.UUID, asset_class: str, *, commit: bool = True
) -> bool:
    row = db.scalar(
        select(FundLabel).where(
            FundLabel.household_id == household_id, FundLabel.asset_class == asset_class
        )
    )
    if row is None:
        return False
    db.delete(row)
    if commit:
        db.commit()
    return True
