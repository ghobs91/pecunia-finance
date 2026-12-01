"""add parent_institution_id to institution

A multi-institution connector (SimpleFIN) stores its credentials on one
connection institution. Banks reported by the connector get their own
institution row that points back to the credential holder, so accounts can
show their real bank instead of the connector's display name.

Revision ID: d4b8e1c6a902
Revises: c3e92a7d5f18
Create Date: 2026-11-25 06:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "d4b8e1c6a902"
down_revision: Union[str, None] = "c3e92a7d5f18"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _inspector():
    return inspect(op.get_bind())


def upgrade() -> None:
    inspector = _inspector()
    columns = {column["name"] for column in inspector.get_columns("institution")}
    indexes = {index["name"] for index in inspector.get_indexes("institution")}
    foreign_keys = {fk["name"] for fk in inspector.get_foreign_keys("institution")}
    if "parent_institution_id" not in columns:
        op.add_column("institution", sa.Column("parent_institution_id", sa.Uuid(), nullable=True))
    if op.f("ix_institution_parent_institution_id") not in indexes:
        op.create_index(
            op.f("ix_institution_parent_institution_id"),
            "institution",
            ["parent_institution_id"],
            unique=False,
        )
    if "fk_institution_parent_institution_id" not in foreign_keys:
        op.create_foreign_key(
            "fk_institution_parent_institution_id",
            "institution",
            "institution",
            ["parent_institution_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    inspector = _inspector()
    columns = {column["name"] for column in inspector.get_columns("institution")}
    indexes = {index["name"] for index in inspector.get_indexes("institution")}
    foreign_keys = {fk["name"] for fk in inspector.get_foreign_keys("institution")}
    if "fk_institution_parent_institution_id" in foreign_keys:
        op.drop_constraint("fk_institution_parent_institution_id", "institution", type_="foreignkey")
    if op.f("ix_institution_parent_institution_id") in indexes:
        op.drop_index(op.f("ix_institution_parent_institution_id"), table_name="institution")
    if "parent_institution_id" in columns:
        op.drop_column("institution", "parent_institution_id")
