"""Database access of the feeds module."""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot.cogs.feeds.models import CveCache, KevSubscription, SeenItem
from bot.cogs.feeds.parsing import CveDetails
from bot.core.errors import InvalidInputError
from bot.utils.time import as_utc

# Seen RSS keys that left the feed are forgotten after this long.
SEEN_RETENTION = timedelta(days=30)


class FeedStore:
    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._db = session_factory

    # --- seen entries ------------------------------------------------------------------

    async def seen_keys(self, source: str) -> set[str] | None:
        """Keys already handled for ``source``, or ``None`` if it was never checked."""
        async with self._db() as session:
            rows = await session.scalars(select(SeenItem.key).where(SeenItem.source == source))
            keys = set(rows.all())
        return keys or None

    async def mark_seen(self, source: str, keys: Iterable[str], now: datetime) -> None:
        rows = [{"source": source, "key": key, "seen_at": now} for key in dict.fromkeys(keys)]
        if not rows:
            return
        async with self._db() as session, session.begin():
            await session.execute(insert(SeenItem).on_conflict_do_nothing(), rows)

    async def forget_old(self, source: str, current: Iterable[str], now: datetime) -> int:
        """Delete keys of ``source`` that are no longer in the feed and older than
        :data:`SEEN_RETENTION`. Keys still in the feed are kept, so they never repost."""
        async with self._db() as session, session.begin():
            result = await session.execute(
                delete(SeenItem).where(
                    SeenItem.source == source,
                    SeenItem.seen_at < now - SEEN_RETENTION,
                    SeenItem.key.not_in(list(current)),
                )
            )
        return result.rowcount or 0

    # --- CVE cache ---------------------------------------------------------------------

    async def cached_cve(self, cve_id: str, max_age: timedelta, now: datetime) -> CveDetails | None:
        async with self._db() as session:
            row = await session.get(CveCache, cve_id)
        if row is None or as_utc(row.fetched_at) < now - max_age:
            return None
        return CveDetails.from_dict(json.loads(row.data))

    async def cache_cve(self, details: CveDetails, now: datetime) -> None:
        async with self._db() as session, session.begin():
            await session.merge(
                CveCache(cve_id=details.cve_id, data=json.dumps(details.to_dict()), fetched_at=now)
            )

    async def prune_cve_cache(self, max_age: timedelta, now: datetime) -> None:
        async with self._db() as session, session.begin():
            await session.execute(delete(CveCache).where(CveCache.fetched_at < now - max_age))

    # --- subscriptions -----------------------------------------------------------------

    async def subscriptions(self, user_id: int | None = None) -> list[tuple[int, str]]:
        """``(user_id, keyword)`` pairs, of one member or of everyone."""
        query = select(KevSubscription.user_id, KevSubscription.keyword).order_by(
            KevSubscription.keyword
        )
        if user_id is not None:
            query = query.where(KevSubscription.user_id == user_id)
        async with self._db() as session:
            return [(row.user_id, row.keyword) for row in await session.execute(query)]

    async def subscribe(self, user_id: int, keyword: str, limit: int) -> bool:
        """Add a subscription. ``False`` if it already exists. Raises
        :class:`InvalidInputError` when the member already has ``limit`` subscriptions."""
        async with self._db() as session, session.begin():
            count = await session.scalar(
                select(func.count())
                .select_from(KevSubscription)
                .where(KevSubscription.user_id == user_id)
            )
            if (count or 0) >= limit:
                raise InvalidInputError(f"You can have at most {limit} keywords.")
            try:
                async with session.begin_nested():
                    session.add(KevSubscription(user_id=user_id, keyword=keyword))
            except IntegrityError:
                return False
        return True

    async def unsubscribe(self, user_id: int, keyword: str) -> bool:
        async with self._db() as session, session.begin():
            result = await session.execute(
                delete(KevSubscription).where(
                    KevSubscription.user_id == user_id, KevSubscription.keyword == keyword
                )
            )
        return bool(result.rowcount)
