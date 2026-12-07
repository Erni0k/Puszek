"""Tables of the onboarding module."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from bot.db.base import Base


class OnboardingMember(Base):
    """Onboarding state of a member.

    ``accepted_at`` is set when the member accepts the rules. While
    ``quarantined_until`` is in the future the member has the newcomer role instead of
    the member role; a task swaps them once it has passed.
    """

    __tablename__ = "onboarding_members"
    __table_args__ = (UniqueConstraint("guild_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger)
    user_id: Mapped[int] = mapped_column(BigInteger)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    quarantined_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    # Set when a quarantine ends (automatically or by staff); no new quarantine after it
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    survey_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
