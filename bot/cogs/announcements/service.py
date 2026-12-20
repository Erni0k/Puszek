"""Checking, previewing, posting, scheduling and cancelling announcements. Used by the
commands and the panel."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import discord
from sqlalchemy import delete, select

from bot.cogs.announcements.logic import (
    announcement_embed,
    announcement_mentions,
    clean_text,
    ping_content,
    ping_role_problem,
    ping_warning,
    validate_schedule,
)
from bot.cogs.announcements.models import ScheduledAnnouncement
from bot.core.errors import UserFacingError
from bot.core.permissions import StaffLevel, staff_level
from bot.utils.time import DateTimeError, parse_local_datetime

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
LIST_LIMIT = 20

Clock = Callable[[], datetime]
PostChannel = discord.TextChannel | discord.Thread


def check_post_channel(
    channel: object, guild: discord.Guild, actor: discord.Member | None = None
) -> PostChannel:
    """A text channel (or thread) of ``guild`` where the bot, and ``actor`` if given,
    can post."""
    if not isinstance(channel, PostChannel) or channel.guild.id != guild.id:
        raise UserFacingError("Pick a text channel on this server.")
    if not channel.permissions_for(guild.me).is_superset(POST_PERMISSIONS):
        raise UserFacingError(
            f"The bot needs View Channel, Send Messages and Embed Links in {channel.mention}."
        )
    if actor is not None and not channel.permissions_for(actor).send_messages:
        raise UserFacingError(f"You cannot send messages in {channel.mention}.")
    return channel


def check_ping(role: discord.Role | None) -> None:
    if role is not None and (problem := ping_role_problem(role)):
        raise UserFacingError(problem)


@dataclass(slots=True)
class Draft:
    """An announcement between the form and sending it."""

    author_id: int
    channel_id: int
    role_id: int | None
    send_at: datetime | None
    title: str | None = None
    content: str = ""


@dataclass(frozen=True, slots=True)
class Preview:
    """The message exactly as it would be posted, and a warning for the author."""

    content: str | None
    embed: discord.Embed
    allowed_mentions: discord.AllowedMentions
    warning: str | None


class AnnouncementService:
    def __init__(self, bot: PuszekBot, clock: Clock) -> None:
        self.bot = bot
        self.clock = clock

    def parse_send_at(self, text: str) -> datetime:
        """A time in the configured zone, at least a minute and at most a year ahead."""
        try:
            send_at = parse_local_datetime(text, self.bot.config.tz)
        except DateTimeError as exc:
            raise UserFacingError(str(exc)) from None
        validate_schedule(send_at, self.clock())
        return send_at

    def preview(self, guild: discord.Guild, draft: Draft) -> Preview:
        warning = None
        if draft.role_id is not None:
            role = guild.get_role(draft.role_id)
            if role is not None:
                warning = ping_warning(role, guild.me.guild_permissions.mention_everyone)
        return Preview(
            content=ping_content(draft.role_id),
            embed=announcement_embed(draft.title, draft.content),
            allowed_mentions=announcement_mentions(draft.role_id),
            warning=warning,
        )

    async def submit(
        self, guild: discord.Guild, actor: discord.Member, draft: Draft
    ) -> ScheduledAnnouncement | discord.Message:
        """Post the draft now, or store it if it has a time. Every check runs again:
        the author's level and the channel may have changed since the preview."""
        if staff_level(actor, self.bot.config.roles) < StaffLevel.ADMIN:
            raise UserFacingError("You need the admin staff level to use this.")
        channel = check_post_channel(guild.get_channel_or_thread(draft.channel_id), guild, actor)
        title, content = clean_text(draft.title, draft.content)
        if draft.send_at is None:
            return await self.post(channel, title, content, draft.role_id)
        if draft.send_at <= self.clock():
            raise UserFacingError("The scheduled time has passed. Run /announce again.")
        async with self.bot.db() as session, session.begin():
            row = ScheduledAnnouncement(
                guild_id=guild.id,
                channel_id=channel.id,
                role_id=draft.role_id,
                title=title,
                content=content,
                send_at=draft.send_at,
                created_by=actor.id,
            )
            session.add(row)
        return row

    async def post(
        self, channel: PostChannel, title: str | None, content: str, role_id: int | None
    ) -> discord.Message:
        if role_id is not None:
            role = channel.guild.get_role(role_id)
            if role is None or ping_role_problem(role):
                raise UserFacingError("The role to ping no longer exists.")
        return await channel.send(
            content=ping_content(role_id),
            embed=announcement_embed(title, content),
            allowed_mentions=announcement_mentions(role_id),
        )

    async def pending(self, limit: int = LIST_LIMIT) -> list[ScheduledAnnouncement]:
        """Announcements waiting to be posted, soonest first."""
        async with self.bot.db() as session:
            rows = await session.scalars(
                select(ScheduledAnnouncement)
                .where(
                    ScheduledAnnouncement.guild_id == self.bot.home_guild_id,
                    ScheduledAnnouncement.sent_at.is_(None),
                    ScheduledAnnouncement.failed.is_(False),
                )
                .order_by(ScheduledAnnouncement.send_at)
                .limit(limit)
            )
            return list(rows)

    async def cancel(self, number: int) -> ScheduledAnnouncement:
        """Delete an announcement that was not posted yet. Returns the deleted row."""
        async with self.bot.db() as session, session.begin():
            row = await session.scalar(
                select(ScheduledAnnouncement).where(
                    ScheduledAnnouncement.id == number,
                    ScheduledAnnouncement.guild_id == self.bot.home_guild_id,
                    ScheduledAnnouncement.sent_at.is_(None),
                )
            )
            if row is None:
                raise UserFacingError("There is no pending announcement with that number.")
            await session.execute(
                delete(ScheduledAnnouncement).where(ScheduledAnnouncement.id == row.id)
            )
        return row
