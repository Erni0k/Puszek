"""Tag names, tag storage and resource lookup of the knowledge module."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot.cogs.knowledge.models import Tag
from bot.config import ResourceCategory

NAME_MAX = 32
# A Discord message holds 2000 characters.
CONTENT_MAX = 2000
_NAME_RE = re.compile(rf"[a-z0-9][a-z0-9_-]{{0,{NAME_MAX - 1}}}")


def normalize_tag_name(raw: str) -> str:
    """Lower-case tag name. Raises :class:`ValueError` with a message for the user."""
    name = raw.strip().lower()
    if not _NAME_RE.fullmatch(name):
        raise ValueError(
            f"Tag names have 1 to {NAME_MAX} characters: letters a-z, digits, - and _, "
            "starting with a letter or digit."
        )
    return name


def check_content(raw: str) -> str:
    content = raw.strip()
    if not content:
        raise ValueError("A tag cannot be empty.")
    if len(content) > CONTENT_MAX:
        raise ValueError(f"A tag can have at most {CONTENT_MAX} characters.")
    return content


def matching_names(names: Iterable[str], current: str, limit: int = 25) -> list[str]:
    """Names for autocomplete: those starting with ``current`` first, then the ones
    containing it, each group sorted."""
    current = current.strip().lower()
    starts = sorted(n for n in names if n.startswith(current))
    contains = sorted(n for n in names if current in n and not n.startswith(current))
    return (starts + contains)[:limit]


def find_category(categories: Iterable[ResourceCategory], name: str) -> ResourceCategory | None:
    wanted = name.strip().casefold()
    return next((c for c in categories if c.name.casefold() == wanted), None)


class TagStore:
    """Tags in the database. Names are cached in memory for autocomplete."""

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._db = session_factory
        self._names: set[str] | None = None

    async def names(self) -> set[str]:
        """All tag names, read from the database on first use."""
        if self._names is None:
            async with self._db() as session:
                self._names = set((await session.scalars(select(Tag.name))).all())
        return self._names

    async def get(self, name: str) -> Tag | None:
        async with self._db() as session:
            return await session.scalar(select(Tag).where(Tag.name == name))

    async def use(self, name: str) -> str | None:
        """The tag's content (counting the use), or ``None`` if there is no such tag."""
        async with self._db() as session, session.begin():
            tag = await session.scalar(select(Tag).where(Tag.name == name))
            if tag is None:
                return None
            await session.execute(update(Tag).where(Tag.id == tag.id).values(uses=Tag.uses + 1))
            return tag.content

    async def add(self, name: str, content: str, author_id: int) -> None:
        """Raises :class:`ValueError` if the name is taken."""
        try:
            async with self._db() as session, session.begin():
                session.add(Tag(name=name, content=content, created_by=author_id))
        except IntegrityError:
            raise ValueError(f"A tag named `{name}` already exists.") from None
        (await self.names()).add(name)

    async def edit(self, name: str, content: str, editor_id: int, now: datetime) -> str:
        """Replace the content. Returns the old content. Raises :class:`ValueError` if
        there is no such tag."""
        async with self._db() as session, session.begin():
            tag = await session.scalar(select(Tag).where(Tag.name == name))
            if tag is None:
                raise ValueError(f"There is no tag named `{name}`.")
            old = tag.content
            tag.content = content
            tag.updated_by = editor_id
            tag.updated_at = now
        return old

    async def delete(self, name: str) -> str:
        """Delete the tag. Returns its content. Raises :class:`ValueError` if missing."""
        async with self._db() as session, session.begin():
            tag = await session.scalar(select(Tag).where(Tag.name == name))
            if tag is None:
                raise ValueError(f"There is no tag named `{name}`.")
            content = tag.content
            await session.execute(delete(Tag).where(Tag.id == tag.id))
        (await self.names()).discard(name)
        return content

    async def all(self) -> list[Tag]:
        async with self._db() as session:
            return list((await session.scalars(select(Tag).order_by(Tag.name))).all())
