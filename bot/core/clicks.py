"""Database access for buttons that add one row per user."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.core.errors import UserFacingError


@asynccontextmanager
async def click_transaction(db: async_sessionmaker) -> AsyncIterator[AsyncSession]:
    """A transaction for a button click that adds one row per user.

    Two clicks at the same time can both find no row and both insert one. The unique
    constraint stops the second, which gets a normal answer instead of an error report.
    """
    try:
        async with db() as session, session.begin():
            yield session
    except IntegrityError:
        raise UserFacingError("You clicked twice at once. Please try again.") from None
