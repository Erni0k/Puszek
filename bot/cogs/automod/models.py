"""Tables of the automod module."""

from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from bot.db.base import Base


class PhishingDomain(Base):
    """A domain from the public phishing list. Replaced as a whole on every refresh and
    kept between restarts, so protection works even if the list cannot be fetched."""

    __tablename__ = "automod_phishing_domains"

    domain: Mapped[str] = mapped_column(String(253), primary_key=True)
