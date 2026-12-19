"""panel initial

Revision ID: 742b3356e971
Revises:
Create Date: 2026-12-19 23:16:02.236414
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "742b3356e971"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("panel",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "panel_audit",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=256), nullable=True),
        sa.Column("before", sa.Text(), nullable=True),
        sa.Column("after", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("panel_audit", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_panel_audit_actor_id"), ["actor_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_panel_audit_created_at"), ["created_at"], unique=False)

    op.create_table(
        "panel_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("csrf_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    with op.batch_alter_table("panel_sessions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_panel_sessions_expires_at"), ["expires_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_panel_sessions_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("panel_sessions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_panel_sessions_user_id"))
        batch_op.drop_index(batch_op.f("ix_panel_sessions_expires_at"))

    op.drop_table("panel_sessions")
    with op.batch_alter_table("panel_audit", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_panel_audit_created_at"))
        batch_op.drop_index(batch_op.f("ix_panel_audit_actor_id"))

    op.drop_table("panel_audit")
