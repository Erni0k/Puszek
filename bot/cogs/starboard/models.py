"""Tables of the starboard module."""

from __future__ import annotations

from sqlalchemy import BigInteger, Integer
from sqlalchemy.orm import Mapped, mapped_column

from bot.db.base import Base


class StarboardEntry(Base):
    """A message copied to the starboard: the copy is ``star_message_id`` in
    ``star_channel_id``."""

    __tablename__ = "starboard_entries"

    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    guild_id: Mapped[int] = mapped_column(BigInteger)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    author_id: Mapped[int] = mapped_column(BigInteger)
    star_channel_id: Mapped[int] = mapped_column(BigInteger)
    star_message_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    stars: Mapped[int] = mapped_column(Integer)
