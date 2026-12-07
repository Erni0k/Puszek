"""moderation initial

Revision ID: 2f4fb75acb76
Revises:
Create Date: 2026-12-07 20:45:24.963416
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2f4fb75acb76"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("moderation",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "moderation_cases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("user_name", sa.String(length=100), nullable=False),
        sa.Column("moderator_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("dm_sent", sa.Boolean(), nullable=True),
        sa.Column("automatic", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("edited_by", sa.BigInteger(), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("moderation_cases", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_moderation_cases_action"), ["action"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_moderation_cases_created_at"), ["created_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_moderation_cases_user_id"), ["user_id"], unique=False)

    op.create_table(
        "moderation_saved_overwrites",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("existed", sa.Boolean(), nullable=False),
        sa.Column("allow", sa.BigInteger(), nullable=False),
        sa.Column("deny", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope", "channel_id", "target_id"),
    )
    with op.batch_alter_table("moderation_saved_overwrites", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_moderation_saved_overwrites_scope"), ["scope"], unique=False
        )

    op.create_table(
        "moderation_tempbans",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "user_id"),
    )
    with op.batch_alter_table("moderation_tempbans", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_moderation_tempbans_expires_at"), ["expires_at"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("moderation_tempbans", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_moderation_tempbans_expires_at"))

    op.drop_table("moderation_tempbans")
    with op.batch_alter_table("moderation_saved_overwrites", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_moderation_saved_overwrites_scope"))

    op.drop_table("moderation_saved_overwrites")
    with op.batch_alter_table("moderation_cases", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_moderation_cases_user_id"))
        batch_op.drop_index(batch_op.f("ix_moderation_cases_created_at"))
        batch_op.drop_index(batch_op.f("ix_moderation_cases_action"))

    op.drop_table("moderation_cases")
