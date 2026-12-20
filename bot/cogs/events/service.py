"""Creating, publishing, cancelling and listing events. Used by the commands and the panel."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

import discord
from sqlalchemy import delete, select, update

from bot.cogs.events.logic import (
    AttendanceRow,
    attendance_rows,
    cancelled_embed,
    check_bot_can_create_events,
    event_embed,
    validate_times,
)
from bot.cogs.events.models import ClubEvent, EventAttendance, EventStatus
from bot.cogs.events.views import build_event_view
from bot.core.errors import UserFacingError
from bot.utils.time import as_utc

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
NO_MENTIONS = discord.AllowedMentions.none()
LIST_LIMIT = 15

Clock = Callable[[], datetime]
VoiceLike = discord.VoiceChannel | discord.StageChannel


def jump_url(event: ClubEvent) -> str | None:
    if event.message_id is None:
        return None
    return f"https://discord.com/channels/{event.guild_id}/{event.channel_id}/{event.message_id}"


@dataclass(frozen=True, slots=True)
class NewEvent:
    """A validated-on-create event. Times are aware UTC datetimes."""

    title: str
    description: str
    start_at: datetime
    end_at: datetime
    location: str | None = None
    voice_channel: VoiceLike | None = None
    announce_in: discord.TextChannel | None = None
    weekly: bool = False


class EventService:
    def __init__(self, bot: PuszekBot, clock: Clock) -> None:
        self.bot = bot
        self.clock = clock

    @property
    def tz(self) -> ZoneInfo:
        return self.bot.config.tz

    def announcement_channel(
        self, guild: discord.Guild, actor: discord.Member, chosen: discord.TextChannel | None
    ) -> discord.TextChannel:
        if chosen is not None:
            if not chosen.permissions_for(actor).send_messages:
                raise UserFacingError("You cannot send messages in that channel yourself.")
        else:
            channel_id = self.bot.settings_store.get(
                "channels.events"
            ) or self.bot.settings_store.get("channels.announcements")
            if channel_id is None:
                raise UserFacingError("Pick announce_in, or set channels.events with /config set.")
            chosen = guild.get_channel(channel_id)  # type: ignore[assignment]
        if not isinstance(chosen, discord.TextChannel) or chosen.guild.id != guild.id:
            raise UserFacingError("The announcement channel must be a text channel here.")
        if not chosen.permissions_for(guild.me).is_superset(POST_PERMISSIONS):
            raise UserFacingError(
                f"The bot needs View Channel, Send Messages and Embed Links in {chosen.mention}."
            )
        return chosen

    async def load_event(self, event_id: int) -> ClubEvent:
        async with self.bot.db() as session:
            event = await session.get(ClubEvent, event_id)
        if event is None or event.guild_id != self.bot.home_guild_id:
            raise UserFacingError("There is no event with that number.")
        return event

    async def fetch_scheduled(
        self, guild: discord.Guild, event: ClubEvent
    ) -> discord.ScheduledEvent | None:
        if event.scheduled_event_id is None:
            return None
        cached = guild.get_scheduled_event(event.scheduled_event_id)
        if cached is not None:
            return cached
        try:
            return await guild.fetch_scheduled_event(event.scheduled_event_id)
        except discord.HTTPException:
            return None

    async def refresh_message(self, event: ClubEvent) -> None:
        """Edit the announcement to match the event (sign-ups, status, buttons)."""
        if event.message_id is None:
            return
        channel = self.bot.get_channel(event.channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            await channel.get_partial_message(event.message_id).edit(
                embed=event_embed(event, len(event.signups)),
                view=build_event_view(event, self.clock()),
            )
        except discord.HTTPException as exc:
            log.info("Could not refresh event %s: HTTP %s", event.id, exc.status)

    async def store(self, event_id: int, **values: Any) -> None:
        async with self.bot.db() as session, session.begin():
            await session.execute(
                update(ClubEvent).where(ClubEvent.id == event_id).values(**values)
            )

    async def publish(self, guild: discord.Guild, event_id: int) -> ClubEvent:
        """Create the Discord scheduled event and post the announcement, whichever is
        missing. Each step is stored as soon as it is done, so calling this again after
        a failure never creates duplicates."""
        event = await self.load_event(event_id)
        if event.scheduled_event_id is None:
            kwargs: dict[str, Any] = {
                "name": event.title,
                "description": event.description,
                "start_time": as_utc(event.start_at),
                "end_time": as_utc(event.end_at),
                "privacy_level": discord.PrivacyLevel.guild_only,
            }
            if event.voice_channel_id is not None:
                stage = isinstance(guild.get_channel(event.voice_channel_id), discord.StageChannel)
                kwargs["channel"] = discord.Object(id=event.voice_channel_id)
                kwargs["entity_type"] = (
                    discord.EntityType.stage_instance if stage else discord.EntityType.voice
                )
            else:
                kwargs["entity_type"] = discord.EntityType.external
                kwargs["location"] = event.location or "-"
            scheduled = await guild.create_scheduled_event(**kwargs)
            event.scheduled_event_id = scheduled.id
            await self.store(event.id, scheduled_event_id=scheduled.id)
        if event.message_id is None:
            channel = guild.get_channel(event.channel_id)
            if not isinstance(channel, discord.TextChannel):
                raise UserFacingError("The announcement channel no longer exists.")
            message = await channel.send(
                embed=event_embed(event, len(event.signups)),
                view=build_event_view(event, self.clock()),
                allowed_mentions=NO_MENTIONS,
            )
            event.message_id = message.id
            await self.store(event.id, message_id=message.id)
        return event

    async def discard(self, guild: discord.Guild, event_id: int) -> None:
        """Undo a half-created event (scheduled event, message and row)."""
        event = await self.load_event(event_id)
        scheduled = await self.fetch_scheduled(guild, event)
        if scheduled is not None:
            try:
                await scheduled.delete()
            except discord.HTTPException:
                log.debug("Scheduled event of %s was already gone", event_id)
        async with self.bot.db() as session, session.begin():
            await session.execute(delete(ClubEvent).where(ClubEvent.id == event_id))

    async def create(self, guild: discord.Guild, actor: discord.Member, new: NewEvent) -> ClubEvent:
        """Check, store and publish an event. Nothing is left behind if publishing fails."""
        if (new.location is None) == (new.voice_channel is None):
            raise UserFacingError("Give either a location or a voice channel.")
        validate_times(new.start_at, new.end_at, self.clock(), weekly=new.weekly)
        channel = self.announcement_channel(guild, actor, new.announce_in)
        check_bot_can_create_events(guild.me.guild_permissions)
        async with self.bot.db() as session, session.begin():
            event = ClubEvent(
                guild_id=guild.id,
                title=new.title,
                description=new.description,
                location=new.location,
                voice_channel_id=new.voice_channel.id if new.voice_channel else None,
                start_at=new.start_at,
                end_at=new.end_at,
                weekly=new.weekly,
                channel_id=channel.id,
                created_by=actor.id,
            )
            session.add(event)
        try:
            return await self.publish(guild, event.id)
        except (discord.HTTPException, UserFacingError) as exc:
            await self.discard(guild, event.id)
            log.info("Could not publish event %s: HTTP %s", event.id, getattr(exc, "status", None))
            raise UserFacingError(
                "The event could not be created. Check the bot's permissions for the "
                "announcement channel and the voice channel."
            ) from None

    async def cancel(self, guild: discord.Guild, event_id: int) -> tuple[ClubEvent, int]:
        """Cancel an event and its weekly repeats and DM the signed-up members.

        Returns the event and the number of members notified.
        """
        found = await self.load_event(event_id)
        if found.status in (EventStatus.ENDED, EventStatus.CANCELLED):
            raise UserFacingError("This event is already over.")
        async with self.bot.db() as session, session.begin():
            row = await session.get(ClubEvent, found.id)
            if row is None:
                raise UserFacingError("There is no event with that number.")
            row.status = EventStatus.CANCELLED
            row.weekly = False
            found = row
        scheduled = await self.fetch_scheduled(guild, found)
        if scheduled is not None:
            try:
                await scheduled.cancel()
            except discord.HTTPException:
                try:
                    await scheduled.delete()
                except discord.HTTPException:
                    log.info("Could not cancel the scheduled event of %s", found.id)
        await self.refresh_message(found)
        notified = 0
        for signup in found.signups:
            member = guild.get_member(signup.user_id)
            if member is None:
                continue
            try:
                await member.send(embed=cancelled_embed(found), allowed_mentions=NO_MENTIONS)
                notified += 1
            except discord.HTTPException:
                continue
        return found, notified

    async def upcoming(self, limit: int = LIST_LIMIT) -> list[ClubEvent]:
        """Scheduled and running events, soonest first."""
        async with self.bot.db() as session:
            events = await session.scalars(
                select(ClubEvent)
                .where(
                    ClubEvent.guild_id == self.bot.home_guild_id,
                    ClubEvent.status.in_((EventStatus.SCHEDULED, EventStatus.ACTIVE)),
                )
                .order_by(ClubEvent.start_at)
                .limit(limit)
            )
            return list(events)

    async def attendance(
        self, guild: discord.Guild, event_id: int
    ) -> tuple[ClubEvent, list[AttendanceRow]]:
        """The event and everyone who signed up or checked in, with current names."""
        event = await self.load_event(event_id)
        async with self.bot.db() as session:
            attendance = (
                await session.scalars(
                    select(EventAttendance).where(EventAttendance.event_id == event.id)
                )
            ).all()
        signup_ids = [signup.user_id for signup in event.signups]
        names = {}
        for user_id in {*signup_ids, *(row.user_id for row in attendance)}:
            member = guild.get_member(user_id)
            if member is not None:
                names[user_id] = member.display_name
        return event, attendance_rows(signup_ids, attendance, names)
