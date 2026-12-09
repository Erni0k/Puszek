"""feeds initial

Revision ID: c2da194a9d00
Revises:
Create Date: 2026-12-09 22:12:14.973445
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c2da194a9d00"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("feeds",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "feeds_cve_cache",
        sa.Column("cve_id", sa.String(length=32), nullable=False),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cve_id"),
    )
    op.create_table(
        "feeds_kev_subscriptions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("keyword", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "keyword"),
    )
    with op.batch_alter_table("feeds_kev_subscriptions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_feeds_kev_subscriptions_user_id"), ["user_id"], unique=False
        )

    op.create_table(
        "feeds_seen_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("key", sa.String(length=512), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "key"),
    )
    with op.batch_alter_table("feeds_seen_items", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_feeds_seen_items_source"), ["source"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("feeds_seen_items", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_feeds_seen_items_source"))

    op.drop_table("feeds_seen_items")
    with op.batch_alter_table("feeds_kev_subscriptions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_feeds_kev_subscriptions_user_id"))

    op.drop_table("feeds_kev_subscriptions")
    op.drop_table("feeds_cve_cache")
