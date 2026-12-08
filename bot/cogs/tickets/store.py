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

    async def claim(self, ticket_id: int, member_id: int) -> bool:
        """Claim an unclaimed ticket. False if someone claimed it already."""
        async with self.sessions() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket_id, Ticket.claimed_by.is_(None))
                .values(claimed_by=member_id)
            )
        return bool(result.rowcount)

    async def claimer(self, ticket_id: int) -> int | None:
        async with self.sessions() as session:
            return await session.scalar(select(Ticket.claimed_by).where(Ticket.id == ticket_id))

    async def close(self, ticket_id: int, closed_at: datetime, closed_by: int, reason: str) -> bool:
        """Mark an open ticket closed. False if it was closed already."""
        async with self.sessions() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket_id, Ticket.closed_at.is_(None))
                .values(closed_at=closed_at, closed_by=closed_by, close_reason=reason)
            )
        return bool(result.rowcount)

    async def set_transcript(self, ticket_id: int, transcript: str) -> None:
        async with self.sessions() as session, session.begin():
            await session.execute(
                update(Ticket).where(Ticket.id == ticket_id).values(transcript=transcript)
            )

    # --- anonymous reports ---------------------------------------------------------------

    async def count_reports(self, guild_id: int, digest: str, since: datetime) -> int:
        async with self.sessions() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(AnonymousReport)
                .where(
                    AnonymousReport.guild_id == guild_id,
                    AnonymousReport.reporter_hash == digest,
                    AnonymousReport.created_at >= since,
                )
            )
        return count or 0

    async def add_report(self, guild_id: int, digest: str, created_at: datetime) -> int:
        async with self.sessions() as session, session.begin():
            row = AnonymousReport(guild_id=guild_id, reporter_hash=digest, created_at=created_at)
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
