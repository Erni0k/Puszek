"""Ticket lifecycle: opening, claiming and closing a ticket.

The database and Discord steps of each change are kept in order here, and a step that
fails undoes the ones before it. The cog only handles the UI.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from bot.cogs.tickets.logic import (
    TicketCategory,
    TranscriptHeader,
    TranscriptMessage,
    format_transcript,
    person,
    thread_members,
    ticket_name,
    ticket_overwrites,
    ticket_title,
    transcript_message,
)
from bot.cogs.tickets.models import Ticket
from bot.core.errors import UserFacingError
from bot.core.permissions import StaffLevel, staff_level
from bot.utils.embeds import Colour, Trusted, info_embed, make_embed
from bot.utils.time import as_utc

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from bot.config import TicketsConfig
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

Clock = Callable[[], datetime]
TicketPlace = discord.Thread | discord.TextChannel
ARCHIVE_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True, attach_files=True
)
NO_MENTIONS = discord.AllowedMentions.none()
AUDIT_REASON = "Ticket"
ABANDONED_REASON = "Ticket place missing"
# A ticket with no place yet may still be being created within this time.
ABANDON_GRACE = timedelta(minutes=5)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class ClosedTicket:
    ticket: Ticket
    # False when the transcript is only in the database
    archived: bool


class TicketService:
    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock

    @property
    def db(self) -> async_sessionmaker:
        return self.bot.db

    @property
    def cfg(self) -> TicketsConfig:
        return self.bot.config.tickets

    def board_roles(self, guild: discord.Guild) -> list[discord.Role]:
        roles = (guild.get_role(role_id) for role_id in self.bot.config.roles.board)
        return [role for role in roles if role is not None]

    def is_board(self, member: discord.Member) -> bool:
        return staff_level(member, self.bot.config.roles) >= StaffLevel.ADMIN

    # --- opening -------------------------------------------------------------------------

    def ticket_parent(self, guild: discord.Guild) -> discord.TextChannel | discord.CategoryChannel:
        """Where tickets are created. Raises when the module is not configured."""
        if self.cfg.mode == "thread":
            parent = guild.get_channel(self.cfg.parent_channel or 0)
            if isinstance(parent, discord.TextChannel):
                return parent
        else:
            category = guild.get_channel(self.cfg.category or 0)
            if isinstance(category, discord.CategoryChannel):
                return category
        raise UserFacingError("Tickets are not set up yet. Please contact the board.")

    async def ensure_can_open(
        self, guild: discord.Guild, author_id: int, category: TicketCategory
    ) -> None:
        """Raise unless tickets are set up and the author has no open ticket in
        ``category``. An abandoned ticket in the way is closed first."""
        self.ticket_parent(guild)
        existing = await self._open_ticket_for(guild.id, author_id, category)
        if existing is not None and await self._is_abandoned(guild, existing):
            await self._close_abandoned(guild, existing)
            existing = None
        if existing is not None:
            where = f" <#{existing.channel_id}>" if existing.channel_id else ""
            raise UserFacingError(
                f"You already have an open ticket in this category{where}. "
                "Close it before opening a new one."
            )
        await self._ensure_below_limit(guild.id, author_id)

    async def _ensure_below_limit(self, guild_id: int, author_id: int) -> None:
        """Opening and closing tickets in a loop would add the board to a new thread and fill
        the archive each time, so closed tickets count too."""
        since = self.clock() - timedelta(hours=self.cfg.open_window_hours)
        async with self.db() as session:
            opened = await session.scalar(
                select(func.count())
                .select_from(Ticket)
                .where(
                    Ticket.guild_id == guild_id,
                    Ticket.author_id == author_id,
                    Ticket.opened_at > since,
                )
            )
        if (opened or 0) >= self.cfg.open_limit:
            raise UserFacingError(
                f"You can open at most {self.cfg.open_limit} tickets "
                f"per {self.cfg.open_window_hours} h."
            )

    async def open(
        self, guild: discord.Guild, author: discord.Member, category: TicketCategory
    ) -> tuple[Ticket, TicketPlace]:
        """Save a ticket, create its place and link the two. The saved ticket is removed
        again when the place cannot be created."""
        parent = self.ticket_parent(guild)
        await self._ensure_below_limit(guild.id, author.id)
        try:
            ticket = await self._add(guild.id, author.id, category)
        except IntegrityError:
            # Raises for a real open ticket; an abandoned one is closed, so try again.
            await self.ensure_can_open(guild, author.id, category)
            ticket = await self._add(guild.id, author.id, category)
        try:
            place = await self._create_place(guild, parent, ticket, category, author)
        except discord.HTTPException as exc:
            await self._delete(ticket.id)
            log.warning("Could not create ticket %s: HTTP %s", ticket.id, exc.status)
            raise UserFacingError(
                "The ticket could not be created. Please contact the board."
            ) from None
        await self._bind(ticket.id, place.id)
        ticket.channel_id = place.id
        return ticket, place

    async def _create_place(
        self,
        guild: discord.Guild,
        parent: discord.TextChannel | discord.CategoryChannel,
        ticket: Ticket,
        category: TicketCategory,
        author: discord.Member,
    ) -> TicketPlace:
        name = ticket_name(ticket.id, category)
        board = self.board_roles(guild)
        if isinstance(parent, discord.CategoryChannel):
            return await guild.create_text_channel(
                name,
                category=parent,
                overwrites=ticket_overwrites(guild.default_role, author, board, guild.me),
                reason=AUDIT_REASON,
            )
        thread = await parent.create_thread(
            name=name,
            type=discord.ChannelType.private_thread,
            invitable=False,
            reason=AUDIT_REASON,
        )
        for member in thread_members(author, board):
            try:
                await thread.add_user(member)
            except discord.HTTPException as exc:
                log.info("Could not add a member to ticket %s: HTTP %s", ticket.id, exc.status)
        return thread

    async def _is_abandoned(self, guild: discord.Guild, ticket: Ticket) -> bool:
        """Whether an open ticket's place is missing. A ticket without a place is only
        abandoned after the grace period; an uncached place counts as missing only when
        Discord says it does not exist (archived threads are not cached)."""
        if ticket.channel_id is None:
            return as_utc(ticket.opened_at) < self.clock() - ABANDON_GRACE
        if guild.get_channel_or_thread(ticket.channel_id) is not None:
            return False
        try:
            await guild.fetch_channel(ticket.channel_id)
        except discord.NotFound:
            return True
        except discord.HTTPException as exc:
            log.info("Could not check ticket %s place: HTTP %s", ticket.id, exc.status)
        return False

    async def _close_abandoned(self, guild: discord.Guild, ticket: Ticket) -> None:
        closed_at = self.clock()
        transcript = self._format(
            guild, ticket, "automatically", closed_at, ABANDONED_REASON, [], unreadable=True
        )
        if await self._close_row(ticket.id, closed_at, None, ABANDONED_REASON, transcript):
            log.warning("Closed abandoned ticket %s", ticket.id)
            await self._archive(guild, ticket, "automatically", ABANDONED_REASON, transcript)

    # --- claiming ------------------------------------------------------------------------

    async def ticket_in(self, channel_id: int | None) -> Ticket:
        """The open ticket whose place is ``channel_id``."""
        async with self.db() as session:
            ticket = await session.scalar(
                select(Ticket).where(
                    Ticket.guild_id == self.bot.home_guild_id,
                    Ticket.channel_id == channel_id,
                    Ticket.closed_at.is_(None),
                )
            )
        if ticket is None:
            raise UserFacingError("This ticket is already closed.")
        return ticket

    async def claim(self, member: discord.Member, channel_id: int | None) -> None:
        if not self.is_board(member):
            raise UserFacingError("Only the board can claim tickets.")
        ticket = await self.ticket_in(channel_id)
        async with self.db() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket.id, Ticket.claimed_by.is_(None))
                .values(claimed_by=member.id)
            )
            if result.rowcount:
                return
            holder = await session.scalar(select(Ticket.claimed_by).where(Ticket.id == ticket.id))
        raise UserFacingError(f"This ticket was already claimed by <@{holder}>.")

    # --- closing -------------------------------------------------------------------------

    async def check_close(self, member: discord.Member, channel_id: int | None) -> Ticket:
        """The open ticket in ``channel_id``. Raises unless ``member`` may close it."""
        ticket = await self.ticket_in(channel_id)
        if member.id != ticket.author_id and not self.is_board(member):
            raise UserFacingError("Only the author and the board can close this ticket.")
        return ticket

    async def close(
        self, guild: discord.Guild, closer: discord.Member, place: TicketPlace, reason: str
    ) -> ClosedTicket:
        """Close the ticket of ``place`` with its transcript and post the transcript to
        the archive channel. The place itself is left to :meth:`retire`, so the closer
        can still be answered in it."""
        ticket = await self.check_close(closer, place.id)
        closed_at = self.clock()
        messages, truncated, unreadable = await self._history(place, ticket)
        transcript = self._format(
            guild,
            ticket,
            person(closer.name, closer.id),
            closed_at,
            reason,
            messages,
            truncated=truncated,
            unreadable=unreadable,
        )
        if not await self._close_row(ticket.id, closed_at, closer.id, reason, transcript):
            raise UserFacingError("This ticket is already closed.")
        archived = await self._archive(guild, ticket, closer.mention, reason, transcript)
        return ClosedTicket(ticket, archived)

    async def _history(
        self, place: TicketPlace, ticket: Ticket
    ) -> tuple[list[TranscriptMessage], bool, bool]:
        """The oldest messages of ``place``, whether some were left out, and whether the
        history could not be read at all."""
        limit = self.cfg.transcript_message_limit
        try:
            # One extra message tells whether any were left out.
            messages = [
                transcript_message(message)
                async for message in place.history(limit=limit + 1, oldest_first=True)
            ]
        except discord.HTTPException as exc:
            # Closing must not depend on the history: the place still has to be retired.
            log.warning("Could not read ticket %s history: HTTP %s", ticket.id, exc.status)
            return [], False, True
        return messages[:limit], len(messages) > limit, False

    def _format(
        self,
        guild: discord.Guild,
        ticket: Ticket,
        closed_by: str,
        closed_at: datetime,
        reason: str,
        messages: Sequence[TranscriptMessage],
        *,
        truncated: bool = False,
        unreadable: bool = False,
    ) -> str:
        def name_of(user_id: int | None) -> str:
            member = guild.get_member(user_id) if user_id is not None else None
            return person(member.name if member else None, user_id)

        header = TranscriptHeader(
            ticket_id=ticket.id,
            category=TicketCategory(ticket.category),
            author=name_of(ticket.author_id),
            # SQLite returns naive datetimes; they are UTC.
            opened_at=as_utc(ticket.opened_at),
            closed_at=closed_at,
            closed_by=closed_by,
            reason=reason,
            claimed_by=name_of(ticket.claimed_by) if ticket.claimed_by else None,
        )
        return format_transcript(
            header, messages, self.bot.config.tz, truncated=truncated, unreadable=unreadable
        )

    async def _archive(
        self,
        guild: discord.Guild,
        ticket: Ticket,
        closed_by: str,
        reason: str,
        transcript: str,
    ) -> bool:
        """Post the transcript to the archive channel. False if that was not possible.
        ``closed_by`` is bot-built text, such as a mention."""
        channel = guild.get_channel(self.cfg.archive_channel or 0)
        if not isinstance(channel, discord.TextChannel) or not channel.permissions_for(
            guild.me
        ).is_superset(ARCHIVE_PERMISSIONS):
            return False
        file = discord.File(
            io.BytesIO(transcript.encode("utf-8")), filename=f"ticket-{ticket.id}.txt"
        )
        try:
            await channel.send(
                embed=make_embed(
                    ticket_title(ticket.id, TicketCategory(ticket.category)),
                    fields=[
                        ("Author", Trusted(f"<@{ticket.author_id}>"), True),
                        ("Closed by", Trusted(closed_by), True),
                        ("Reason", reason, False),
                    ],
                    colour=Colour.LOG,
                ),
                file=file,
                allowed_mentions=NO_MENTIONS,
            )
        except discord.HTTPException as exc:
            log.warning("Could not archive ticket %s: HTTP %s", ticket.id, exc.status)
            return False
        return True

    async def retire(self, place: TicketPlace, closer: discord.Member, reason: str) -> bool:
        """Lock and archive a ticket thread, or delete a ticket channel. False if that
        failed and has to be done by hand."""
        if isinstance(place, discord.Thread):
            try:
                await place.send(
                    embed=info_embed(
                        "Ticket closed",
                        Trusted(f"Closed by {closer.mention}."),
                        fields=[("Reason", reason, False)],
                    ),
                    allowed_mentions=NO_MENTIONS,
                )
            except discord.HTTPException as exc:
                log.info("Could not post closing note in %s: HTTP %s", place.id, exc.status)
        try:
            if isinstance(place, discord.Thread):
                await place.edit(archived=True, locked=True, reason=AUDIT_REASON)
            else:
                await place.delete(reason=AUDIT_REASON)
        except discord.HTTPException as exc:
            log.warning("Could not retire ticket place %s: HTTP %s", place.id, exc.status)
            return False
        return True

    # --- rows ----------------------------------------------------------------------------

    async def _open_ticket_for(
        self, guild_id: int, author_id: int, category: TicketCategory
    ) -> Ticket | None:
        async with self.db() as session:
            return await session.scalar(
                select(Ticket).where(
                    Ticket.guild_id == guild_id,
                    Ticket.author_id == author_id,
                    Ticket.category == category.value,
                    Ticket.closed_at.is_(None),
                )
            )

    async def _add(self, guild_id: int, author_id: int, category: TicketCategory) -> Ticket:
        """Insert an open ticket. Raises ``IntegrityError`` if one is already open."""
        async with self.db() as session, session.begin():
            ticket = Ticket(
                guild_id=guild_id,
                category=category.value,
                author_id=author_id,
                opened_at=self.clock(),
            )
            session.add(ticket)
        return ticket

    async def _delete(self, ticket_id: int) -> None:
        async with self.db() as session, session.begin():
            await session.execute(delete(Ticket).where(Ticket.id == ticket_id))

    async def _close_row(
        self,
        ticket_id: int,
        closed_at: datetime,
        closed_by: int | None,
        reason: str,
        transcript: str,
    ) -> bool:
        """Close an open ticket together with its transcript. False if it was closed
        already."""
        async with self.db() as session, session.begin():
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

    async def purge_transcripts(self) -> int:
        """Delete transcripts past their retention period. Returns the number deleted."""
        cutoff = self.clock() - timedelta(days=self.cfg.transcript_retention_days)
        async with self.db() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.closed_at < cutoff, Ticket.transcript.is_not(None))
                .values(transcript=None)
            )
        return result.rowcount

    async def _bind(self, ticket_id: int, channel_id: int) -> None:
        async with self.db() as session, session.begin():
            await session.execute(
                update(Ticket).where(Ticket.id == ticket_id).values(channel_id=channel_id)
            )


__all__ = ["ClosedTicket", "TicketPlace", "TicketService"]
