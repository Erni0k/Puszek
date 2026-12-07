"""events initial

Revision ID: df416b9fd665
Revises:
Create Date: 2026-12-07 22:07:10.791023
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "df416b9fd665"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("events",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "events_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("location", sa.String(length=100), nullable=True),
        sa.Column("voice_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("weekly", sa.Boolean(), nullable=False),
        sa.Column("series_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("scheduled_event_id", sa.BigInteger(), nullable=True),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("events_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_events_events_end_at"), ["end_at"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_events_events_message_id"), ["message_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_events_events_start_at"), ["start_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_events_events_status"), ["status"], unique=False)

    op.create_table(
        "events_attendance",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("user_name", sa.String(length=100), nullable=False),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events_events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "user_id"),
    )
    with op.batch_alter_table("events_attendance", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_events_attendance_event_id"), ["event_id"], unique=False
        )

    op.create_table(
        "events_signups",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("signed_up_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reminded_24h", sa.Boolean(), nullable=False),
        sa.Column("reminded_1h", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events_events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "user_id"),
    )
    with op.batch_alter_table("events_signups", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_events_signups_event_id"), ["event_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("events_signups", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_events_signups_event_id"))

    op.drop_table("events_signups")
    with op.batch_alter_table("events_attendance", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_events_attendance_event_id"))

    op.drop_table("events_attendance")
    with op.batch_alter_table("events_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_events_events_status"))
        batch_op.drop_index(batch_op.f("ix_events_events_start_at"))
        batch_op.drop_index(batch_op.f("ix_events_events_message_id"))
        batch_op.drop_index(batch_op.f("ix_events_events_end_at"))

    op.drop_table("events_events")
