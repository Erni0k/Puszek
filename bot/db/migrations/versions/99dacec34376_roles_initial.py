"""roles initial

Revision ID: 99dacec34376
Revises:
Create Date: 2026-12-07 20:59:20.781231
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "99dacec34376"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("roles",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "roles_panels",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("style", sa.String(length=10), nullable=False),
        sa.Column("exclusive", sa.Boolean(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "name"),
    )
    with op.batch_alter_table("roles_panels", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_roles_panels_message_id"), ["message_id"], unique=False
        )

    op.create_table(
        "roles_panel_entries",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("panel_id", sa.Integer(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("emoji", sa.String(length=64), nullable=True),
        sa.Column("description", sa.String(length=100), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["panel_id"], ["roles_panels.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("panel_id", "role_id"),
    )
    with op.batch_alter_table("roles_panel_entries", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_roles_panel_entries_panel_id"), ["panel_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("roles_panel_entries", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_roles_panel_entries_panel_id"))
    op.drop_table("roles_panel_entries")
    with op.batch_alter_table("roles_panels", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_roles_panels_message_id"))
    op.drop_table("roles_panels")
