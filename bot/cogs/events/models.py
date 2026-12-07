"""Tables of the events module."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from bot.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class EventStatus:
    SCHEDULED = "scheduled"
    ACTIVE = "active"
    ENDED = "ended"
    CANCELLED = "cancelled"


class ClubEvent(Base):
    """One occurrence of a club event. Times are stored in UTC.

    A weekly event is a chain of occurrences: when one ends, the next one is created
    (``series_id`` points at the first) and ``weekly`` moves to the new row.
    Clicks are only accepted on the message stored in ``message_id``.
    """

    __tablename__ = "events_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(1000))
    location: Mapped[str | None] = mapped_column(String(100), nullable=True)
    voice_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    weekly: Mapped[bool] = mapped_column(Boolean, default=False)
    series_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default=EventStatus.SCHEDULED, index=True)
    scheduled_event_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    created_by: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    signups: Mapped[list[EventSignup]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin"
    )


class EventSignup(Base):
    """A member signed up for an event. The reminder flags are stored so a restart
    neither repeats nor skips a reminder."""

    __tablename__ = "events_signups"
    __table_args__ = (UniqueConstraint("event_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events_events.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger)
    signed_up_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    reminded_24h: Mapped[bool] = mapped_column(Boolean, default=False)
    reminded_1h: Mapped[bool] = mapped_column(Boolean, default=False)

    event: Mapped[ClubEvent] = relationship(back_populates="signups")


class EventAttendance(Base):
    """A member who checked in while the event was running."""

    __tablename__ = "events_attendance"
    __table_args__ = (UniqueConstraint("event_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events_events.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger)
    user_name: Mapped[str] = mapped_column(String(100))
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
