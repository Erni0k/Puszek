"""announcements initial

Revision ID: ee64d970db52
Revises:
Create Date: 2026-12-07 22:07:17.620285
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ee64d970db52"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("announcements",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "announcements_polls",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("question", sa.String(length=256), nullable=False),
        sa.Column("options", sa.Text(), nullable=False),
        sa.Column("anonymous", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed", sa.Boolean(), nullable=False),
        sa.Column("results", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("announcements_polls", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_announcements_polls_closed"), ["closed"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_announcements_polls_ends_at"), ["ends_at"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_announcements_polls_message_id"), ["message_id"], unique=False
        )

    op.create_table(
        "announcements_scheduled",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.String(length=256), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("failed", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("announcements_scheduled", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_announcements_scheduled_send_at"), ["send_at"], unique=False
        )

    op.create_table(
        "announcements_poll_votes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("poll_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("option", sa.Integer(), nullable=False),
        sa.Column("voted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["poll_id"], ["announcements_polls.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("poll_id", "user_id"),
    )
    with op.batch_alter_table("announcements_poll_votes", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_announcements_poll_votes_poll_id"), ["poll_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("announcements_poll_votes", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_announcements_poll_votes_poll_id"))

    op.drop_table("announcements_poll_votes")
    with op.batch_alter_table("announcements_scheduled", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_announcements_scheduled_send_at"))

    op.drop_table("announcements_scheduled")
    with op.batch_alter_table("announcements_polls", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_announcements_polls_message_id"))
        batch_op.drop_index(batch_op.f("ix_announcements_polls_ends_at"))
        batch_op.drop_index(batch_op.f("ix_announcements_polls_closed"))

    op.drop_table("announcements_polls")
