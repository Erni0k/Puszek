"""Database base classes and engine helpers."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Declarative base for all models. Cogs define their models on this."""


def create_engine(database_url: str) -> AsyncEngine:
    """Create the async engine, making sure a SQLite directory exists."""
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    # Without hide_parameters an exception quotes the row it failed on, so message text and
    # names would end up in the process log.
    return create_async_engine(url, hide_parameters=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
