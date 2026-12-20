"""Panel login sessions.

The browser holds a random session token in a cookie; the database holds only its SHA-256
hash. The CSRF token is derived from the session token, so it can be handed out again by
``/api/me`` without being stored in the clear.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot.cogs.panel.models import PanelSession
from bot.utils.time import as_utc

MAX_SESSIONS_PER_USER = 5
Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token_for(session_token: str) -> str:
    return hmac.new(session_token.encode(), b"puszek-panel-csrf", hashlib.sha256).hexdigest()


@dataclass(frozen=True, slots=True)
class ActiveSession:
    id: int
    user_id: int
    token: str
    csrf_hash: str

    @property
    def csrf_token(self) -> str:
        return csrf_token_for(self.token)

    def csrf_matches(self, candidate: str | None) -> bool:
        if not candidate:
            return False
        return hmac.compare_digest(token_hash(candidate), self.csrf_hash)


class SessionStore:
    def __init__(self, db: async_sessionmaker, lifetime: timedelta, clock: Clock = _utcnow) -> None:
        self._db = db
        self.lifetime = lifetime
        self._clock = clock

    async def create(self, user_id: int) -> ActiveSession:
        """Start a session; the user's oldest sessions beyond the limit are ended."""
        now = self._clock()
        token = secrets.token_urlsafe(32)
        row = PanelSession(
            token_hash=token_hash(token),
            user_id=user_id,
            csrf_hash=token_hash(csrf_token_for(token)),
            created_at=now,
            expires_at=now + self.lifetime,
            last_seen_at=now,
        )
        async with self._db() as session, session.begin():
            await session.execute(delete(PanelSession).where(PanelSession.expires_at <= now))
            session.add(row)
            await session.flush()
            stale = await session.scalars(
                select(PanelSession.id)
                .where(PanelSession.user_id == user_id)
                .order_by(PanelSession.created_at.desc(), PanelSession.id.desc())
                .offset(MAX_SESSIONS_PER_USER)
            )
            stale_ids = list(stale)
            if stale_ids:
                await session.execute(delete(PanelSession).where(PanelSession.id.in_(stale_ids)))
        return ActiveSession(row.id, user_id, token, row.csrf_hash)

    async def get(self, token: str) -> ActiveSession | None:
        """The live session for ``token``; an expired one is deleted."""
        now = self._clock()
        async with self._db() as session, session.begin():
            row = await session.scalar(
                select(PanelSession).where(PanelSession.token_hash == token_hash(token))
            )
            if row is None:
                return None
            if as_utc(row.expires_at) <= now:
                await session.delete(row)
                return None
            row.last_seen_at = now
            return ActiveSession(row.id, row.user_id, token, row.csrf_hash)

    async def delete(self, session_id: int) -> None:
        async with self._db() as session, session.begin():
            await session.execute(delete(PanelSession).where(PanelSession.id == session_id))

    async def delete_token(self, token: str) -> None:
        async with self._db() as session, session.begin():
            await session.execute(
                delete(PanelSession).where(PanelSession.token_hash == token_hash(token))
            )

    async def delete_user(self, user_id: int) -> None:
        async with self._db() as session, session.begin():
            await session.execute(delete(PanelSession).where(PanelSession.user_id == user_id))


async def delete_expired_sessions(db: async_sessionmaker, now: datetime | None = None) -> int:
    """Delete the sessions that have expired. Returns how many there were."""
    async with db() as session, session.begin():
        result = await session.execute(
            delete(PanelSession).where(PanelSession.expires_at <= (now or _utcnow()))
        )
    return result.rowcount


async def delete_all_sessions(db: async_sessionmaker) -> int:
    """Log everyone out of the panel. Returns how many sessions were ended."""
    async with db() as session, session.begin():
        result = await session.execute(delete(PanelSession))
    return result.rowcount
