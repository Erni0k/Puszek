"""starboard initial

Revision ID: bc58db380d63
Revises:
Create Date: 2026-12-14 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "bc58db380d63"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("starboard",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "starboard_entries",
        sa.Column("message_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("star_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("star_message_id", sa.BigInteger(), nullable=False),
        sa.Column("stars", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("message_id"),
        sa.UniqueConstraint("star_message_id"),
    )


def downgrade() -> None:
    op.drop_table("starboard_entries")
