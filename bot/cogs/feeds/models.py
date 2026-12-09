"""Tables of the feeds module."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from bot.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SeenItem(Base):
    """An entry already handled: posted, or present when its source was first checked.

    ``source`` is ``rss:<feed name>`` or ``kev``; ``key`` is the GUID or link of an RSS
    entry, or the CVE ID of a KEV entry.
    """

    __tablename__ = "feeds_seen_items"
    __table_args__ = (UniqueConstraint("source", "key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(80), index=True)
    key: Mapped[str] = mapped_column(String(512))
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class CveCache(Base):
    """A parsed NVD answer for ``/cve``, reused until it is older than the cache time."""

    __tablename__ = "feeds_cve_cache"

    cve_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    data: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class KevSubscription(Base):
    """A member who gets a DM when a new KEV entry matches ``keyword``."""

    __tablename__ = "feeds_kev_subscriptions"
    __table_args__ = (UniqueConstraint("user_id", "keyword"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    keyword: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
