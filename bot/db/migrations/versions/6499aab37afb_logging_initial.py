"""logging initial

Revision ID: 6499aab37afb
Revises:
Create Date: 2026-12-07 20:30:39.032616
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6499aab37afb"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("logging",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "logging_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("log_channel", sa.String(length=40), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("subject_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("logging_events", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_logging_events_created_at"), ["created_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_logging_events_kind"), ["kind"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_logging_events_subject_id"), ["subject_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("logging_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_logging_events_subject_id"))
        batch_op.drop_index(batch_op.f("ix_logging_events_kind"))
        batch_op.drop_index(batch_op.f("ix_logging_events_created_at"))

    op.drop_table("logging_events")
