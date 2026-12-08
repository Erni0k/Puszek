"""tickets initial

Revision ID: de6e1430e44f
Revises:
Create Date: 2026-12-09 00:18:26.312877
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "de6e1430e44f"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("tickets",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tickets_anonymous_reports",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("reporter_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("tickets_anonymous_reports", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_tickets_anonymous_reports_created_at"), ["created_at"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_tickets_anonymous_reports_reporter_hash"),
            ["reporter_hash"],
            unique=False,
        )

    op.create_table(
        "tickets_tickets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_by", sa.BigInteger(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by", sa.BigInteger(), nullable=True),
        sa.Column("close_reason", sa.Text(), nullable=True),
        sa.Column("transcript", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("tickets_tickets", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_tickets_tickets_channel_id"), ["channel_id"], unique=False
        )
        batch_op.create_index(
            "ix_tickets_tickets_one_open",
            ["guild_id", "author_id", "category"],
            unique=True,
            sqlite_where=sa.text("closed_at IS NULL"),
        )


def downgrade() -> None:
    with op.batch_alter_table("tickets_tickets", schema=None) as batch_op:
        batch_op.drop_index("ix_tickets_tickets_one_open")
        batch_op.drop_index(batch_op.f("ix_tickets_tickets_channel_id"))

    op.drop_table("tickets_tickets")
    with op.batch_alter_table("tickets_anonymous_reports", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tickets_anonymous_reports_reporter_hash"))
        batch_op.drop_index(batch_op.f("ix_tickets_anonymous_reports_created_at"))

    op.drop_table("tickets_anonymous_reports")
