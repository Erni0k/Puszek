"""delete the settings and states of the removed modules

Revision ID: c5e20f7a91d4
Revises: 4a4bf18d0775
Create Date: 2026-12-16 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e20f7a91d4"
down_revision: str | Sequence[str] | None = "4a4bf18d0775"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REMOVED_SETTINGS = ("channels.suggestions", "channels.starboard", "starboard.threshold")
REMOVED_MODULES = ("tickets", "suggestions", "starboard", "knowledge")


def upgrade() -> None:
    settings = sa.table("core_settings", sa.column("key", sa.String))
    states = sa.table("core_module_state", sa.column("module", sa.String))
    op.execute(sa.delete(settings).where(settings.c.key.in_(REMOVED_SETTINGS)))
    op.execute(sa.delete(states).where(states.c.module.in_(REMOVED_MODULES)))


def downgrade() -> None:
    """The deleted rows are not needed by any version that can read this schema."""
