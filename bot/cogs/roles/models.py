"""Tables of the roles module."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from bot.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class RolePanel(Base):
    """A self-role panel. ``message_id`` is set once the panel is posted.

    Clicks are only accepted on the message stored here, so a custom ID copied onto
    another message does nothing.
    """

    __tablename__ = "roles_panels"
    __table_args__ = (UniqueConstraint("guild_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(256))
    description: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    # "buttons" or "select"
    style: Mapped[str] = mapped_column(String(10), default="buttons")
    # Only one role of the panel at a time (picking one removes the others)
    exclusive: Mapped[bool] = mapped_column(Boolean, default=False)
    channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    created_by: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    entries: Mapped[list[RolePanelEntry]] = relationship(
        back_populates="panel",
        cascade="all, delete-orphan",
        order_by="RolePanelEntry.position",
        lazy="selectin",
    )


class RolePanelEntry(Base):
    """A role on a panel, shown as a button or a select option."""

    __tablename__ = "roles_panel_entries"
    __table_args__ = (UniqueConstraint("panel_id", "role_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    panel_id: Mapped[int] = mapped_column(
        ForeignKey("roles_panels.id", ondelete="CASCADE"), index=True
    )
    role_id: Mapped[int] = mapped_column(BigInteger)
    label: Mapped[str] = mapped_column(String(80))
    emoji: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(String(100), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    panel: Mapped[RolePanel] = relationship(back_populates="entries")
