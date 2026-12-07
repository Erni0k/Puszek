"""onboarding initial

Revision ID: 3c1e7d5a9b20
Revises:
Create Date: 2026-12-07 20:59:20.781231
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3c1e7d5a9b20"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("onboarding",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "onboarding_members",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("quarantined_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("survey_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "user_id"),
    )
    with op.batch_alter_table("onboarding_members", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_onboarding_members_quarantined_until"),
            ["quarantined_until"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("onboarding_members", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_onboarding_members_quarantined_until"))
    op.drop_table("onboarding_members")
