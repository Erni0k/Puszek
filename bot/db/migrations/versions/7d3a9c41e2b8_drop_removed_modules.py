"""drop the tables of the removed tickets, suggestions, knowledge and starboard modules

Revision ID: 7d3a9c41e2b8
Revises: 59f09bd0b12a, 9da267ed94e1, bc58db380d63, de6e1430e44f
Create Date: 2026-12-16 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "7d3a9c41e2b8"
down_revision: str | Sequence[str] | None = (
    "59f09bd0b12a",
    "9da267ed94e1",
    "bc58db380d63",
    "de6e1430e44f",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Overwrite the dropped rows. SQLite would otherwise keep them in the file and in backups.
    # VACUUM also removes them, but needs more temporary space than the container may have.
    op.execute("PRAGMA secure_delete = ON")
    op.drop_table("suggestions_votes", if_exists=True)
    op.drop_table("suggestions_suggestions", if_exists=True)
    op.drop_table("knowledge_tags", if_exists=True)
    op.drop_table("starboard_entries", if_exists=True)
    op.drop_table("tickets_tickets", if_exists=True)
    op.drop_table("tickets_anonymous_reports", if_exists=True)


def downgrade() -> None:
    raise NotImplementedError("The removed modules are gone; restore a database backup instead")
