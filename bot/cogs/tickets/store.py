"""Database access of the tickets module. Every method runs in its own short session."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select, update

from bot.cogs.tickets.models import AnonymousReport, Ticket

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from bot.cogs.tickets.logic import TicketCategory


class TicketStore:
    def __init__(self, sessions: async_sessionmaker) -> None:
        self.sessions = sessions

    # --- tickets -------------------------------------------------------------------------

    async def open_ticket_for(
        self, guild_id: int, author_id: int, category: TicketCategory
    ) -> Ticket | None:
        async with self.sessions() as session:
            return await session.scalar(
                select(Ticket).where(
                    Ticket.guild_id == guild_id,
                    Ticket.author_id == author_id,
                    Ticket.category == category.value,
                    Ticket.closed_at.is_(None),
                )
            )

    async def open_ticket_in(self, guild_id: int, channel_id: int | None) -> Ticket | None:
        async with self.sessions() as session:
            return await session.scalar(
                select(Ticket).where(
                    Ticket.guild_id == guild_id,
                    Ticket.channel_id == channel_id,
                    Ticket.closed_at.is_(None),
                )
            )

    async def add_ticket(
        self, guild_id: int, author_id: int, category: TicketCategory, opened_at: datetime
    ) -> Ticket:
        """Insert an open ticket. Raises ``IntegrityError`` if one is already open."""
        async with self.sessions() as session, session.begin():
            ticket = Ticket(
                guild_id=guild_id,
                category=category.value,
                author_id=author_id,
                opened_at=opened_at,
            )
            session.add(ticket)
        return ticket

    async def delete_ticket(self, ticket_id: int) -> None:
        async with self.sessions() as session, session.begin():
            await session.execute(delete(Ticket).where(Ticket.id == ticket_id))

    async def set_channel(self, ticket_id: int, channel_id: int) -> None:
        async with self.sessions() as session, session.begin():
            await session.execute(
                update(Ticket).where(Ticket.id == ticket_id).values(channel_id=channel_id)
            )

    async def claim(self, ticket_id: int, member_id: int) -> int | None:
        """Claim an unclaimed ticket. Returns ``None`` if this call claimed it, otherwise
        the member who holds the claim."""
        async with self.sessions() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket_id, Ticket.claimed_by.is_(None))
                .values(claimed_by=member_id)
            )
            if result.rowcount:
                return None
            return await session.scalar(select(Ticket.claimed_by).where(Ticket.id == ticket_id))

    async def close(
        self, ticket_id: int, closed_at: datetime, closed_by: int, reason: str, transcript: str
    ) -> bool:
        """Mark an open ticket closed together with its transcript. False if it was
        closed already."""
        async with self.sessions() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket_id, Ticket.closed_at.is_(None))
                .values(
                    closed_at=closed_at,
                    closed_by=closed_by,
                    close_reason=reason,
                    transcript=transcript,
                )
            )
        return bool(result.rowcount)

    # --- anonymous reports ---------------------------------------------------------------

    async def add_report_within_limit(
        self, guild_id: int, digest: str, now: datetime, since: datetime, limit: int
    ) -> int | None:
        """Record a report unless the reporter already sent ``limit`` reports since
        ``since``. Returns the new report ID, or ``None`` when over the limit."""
        async with self.sessions() as session, session.begin():
            count = await session.scalar(
                select(func.count())
                .select_from(AnonymousReport)
                .where(
                    AnonymousReport.guild_id == guild_id,
                    AnonymousReport.reporter_hash == digest,
                    AnonymousReport.created_at >= since,
                )
            )
            if (count or 0) >= limit:
                return None
            row = AnonymousReport(guild_id=guild_id, reporter_hash=digest, created_at=now)
            session.add(row)
        return row.id

    async def delete_report(self, report_id: int) -> None:
        async with self.sessions() as session, session.begin():
            await session.execute(delete(AnonymousReport).where(AnonymousReport.id == report_id))

    async def set_report_message(self, report_id: int, message_id: int) -> None:
        async with self.sessions() as session, session.begin():
            await session.execute(
                update(AnonymousReport)
                .where(AnonymousReport.id == report_id)
                .values(message_id=message_id)
            )
