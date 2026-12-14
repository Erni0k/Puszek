"""Club events: Discord scheduled events, sign-ups, DM reminders, weekly repeats and
attendance."""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import delete, or_, select, update

from bot.cogs.events.logic import (
    REMINDER_OFFSETS,
    Phase,
    Reminder,
    attendance_csv,
    attendance_rows,
    cancelled_embed,
    check_bot_can_create_events,
    choice_name,
    due_reminder,
    event_embed,
    export_filename,
    list_line,
    next_occurrence,
    phase,
    reminder_embed,
    reminder_flags,
    reminders_passed,
    validate_times,
)
from bot.cogs.events.models import ClubEvent, EventAttendance, EventSignup, EventStatus
from bot.cogs.events.views import CHECKIN, SIGNUP, EventButton, build_event_view
from bot.core.clicks import click_transaction
from bot.core.errors import UserFacingError, report_error
from bot.core.permissions import StaffLevel, require_staff
from bot.utils.coalesce import Coalescer
from bot.utils.embeds import Trusted, info_embed, success_embed
from bot.utils.time import DateTimeError, as_utc, discord_timestamp, parse_local_datetime

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

TASK_INTERVAL_SECONDS = 60
EVENT_ID_RE = re.compile(r"[0-9]{1,18}")  # fits into a SQLite integer
POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
NO_MENTIONS = discord.AllowedMentions.none()
# Weekly occurrences waiting to be published are retried for this long after their start.
PUBLISH_GRACE = timedelta(hours=1)
LIST_LIMIT = 15

Clock = Callable[[], datetime]
VoiceLike = discord.VoiceChannel | discord.StageChannel


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _context(interaction: discord.Interaction[Any]) -> tuple[discord.Guild, discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.guild, interaction.user


def _jump_url(event: ClubEvent) -> str | None:
    if event.message_id is None:
        return None
    return f"https://discord.com/channels/{event.guild_id}/{event.channel_id}/{event.message_id}"


class Events(commands.Cog):
    event_group = app_commands.Group(
        name="event",
        description="Club events",
        guild_only=True,
        default_permissions=discord.Permissions(manage_events=True),
    )
    attendance_group = app_commands.Group(
        name="attendance", description="Attendance lists", parent=event_group
    )

    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock
        self.refreshes = Coalescer()

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(EventButton)
        self.event_task.start()

    async def cog_unload(self) -> None:
        self.event_task.cancel()
        self.bot.remove_dynamic_items(EventButton)

    # --- helpers -------------------------------------------------------------------------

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

    async def refresh_signups(self, event_id: int) -> None:
        await self.refresh_message(await self.load_event(event_id))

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

    # --- commands ------------------------------------------------------------------------

    async def event_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        async with self.bot.db() as session:
            query = (
                select(ClubEvent)
                .where(ClubEvent.guild_id == self.bot.home_guild_id)
                .order_by(ClubEvent.start_at.desc())
                .limit(25)
            )
            text = current.strip().lstrip("#")[:100]
            if EVENT_ID_RE.fullmatch(text):
                query = query.where(ClubEvent.id == int(text))
            elif text:
                query = query.where(ClubEvent.title.contains(text, autoescape=True))
            events = (await session.scalars(query)).all()
        return [app_commands.Choice(name=choice_name(e, self.tz), value=e.id) for e in events]

    @event_group.command(name="create", description="Create an event with a sign-up button")
    @app_commands.describe(
        title="Event name",
        description="What the event is about",
        start="Start, e.g. 2026-12-10 18:00 (Europe/Warsaw time)",
        end="End, e.g. 2026-12-10 20:00 or just 20:00 on the start day",
        location="Place, e.g. room 204 (or pick a voice channel)",
        voice_channel="Voice or stage channel (instead of a place)",
        announce_in="Channel for the announcement (default: channels.events)",
        weekly="Repeat every week at the same time",
    )
    @require_staff(StaffLevel.MODERATOR)
    async def create(
        self,
        interaction: discord.Interaction,
        title: app_commands.Range[str, 1, 100],
        description: app_commands.Range[str, 1, 1000],
        start: app_commands.Range[str, 1, 40],
        end: app_commands.Range[str, 1, 40],
        location: app_commands.Range[str, 1, 100] | None = None,
        voice_channel: VoiceLike | None = None,
        announce_in: discord.TextChannel | None = None,
        weekly: bool = False,
    ) -> None:
        guild, actor = _context(interaction)
        if (location is None) == (voice_channel is None):
            raise UserFacingError("Give either a location or a voice channel.")
        try:
            start_at = parse_local_datetime(start, self.tz)
            end_at = parse_local_datetime(end, self.tz, base=start_at)
        except DateTimeError as exc:
            raise UserFacingError(str(exc)) from None
        validate_times(start_at, end_at, self.clock(), weekly=weekly)
        channel = self.announcement_channel(guild, actor, announce_in)
        check_bot_can_create_events(guild.me.guild_permissions)

        await interaction.response.defer(ephemeral=True)
        async with self.bot.db() as session, session.begin():
            event = ClubEvent(
                guild_id=guild.id,
                title=title,
                description=description,
                location=location,
                voice_channel_id=voice_channel.id if voice_channel else None,
                start_at=start_at,
                end_at=end_at,
                weekly=weekly,
                channel_id=channel.id,
                created_by=actor.id,
            )
            session.add(event)
        try:
            event = await self.publish(guild, event.id)
        except (discord.HTTPException, UserFacingError) as exc:
            await self.discard(guild, event.id)
            status = getattr(exc, "status", None)
            log.info("Could not publish event %s: HTTP %s", event.id, status)
            raise UserFacingError(
                "The event could not be created. Check the bot's permissions for the "
                "announcement channel and the voice channel."
            ) from None
        await interaction.followup.send(
            embed=success_embed(
                "Event created",
                Trusted(
                    f"Event `#{event.id}` starts {discord_timestamp(start_at, 'F')}.\n"
                    f"{_jump_url(event)}"
                ),
            ),
            ephemeral=True,
        )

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

    @event_group.command(name="cancel", description="Cancel an event (and its weekly repeats)")
    @app_commands.describe(event="Event to cancel")
    @app_commands.autocomplete(event=event_autocomplete)
    @require_staff(StaffLevel.MODERATOR)
    async def cancel(self, interaction: discord.Interaction, event: int) -> None:
        guild, _ = _context(interaction)
        found = await self.load_event(event)
        if found.status in (EventStatus.ENDED, EventStatus.CANCELLED):
            raise UserFacingError("This event is already over.")
        await interaction.response.defer(ephemeral=True)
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
        await interaction.followup.send(
            embed=success_embed(
                "Event cancelled",
                f"Event #{found.id} was cancelled; {notified} member(s) notified.",
            ),
            ephemeral=True,
        )

    @event_group.command(name="list", description="List upcoming events")
    @require_staff(StaffLevel.MODERATOR)
    async def list_(self, interaction: discord.Interaction) -> None:
        async with self.bot.db() as session:
            events = (
                await session.scalars(
                    select(ClubEvent)
                    .where(
                        ClubEvent.guild_id == self.bot.home_guild_id,
                        ClubEvent.status.in_((EventStatus.SCHEDULED, EventStatus.ACTIVE)),
                    )
                    .order_by(ClubEvent.start_at)
                    .limit(LIST_LIMIT)
                )
            ).all()
        lines = [f"{list_line(event)}\n{_jump_url(event) or ''}".rstrip() for event in events]
        await interaction.response.send_message(
            embed=info_embed("Upcoming events", Trusted("\n".join(lines) or "No upcoming events.")),
            ephemeral=True,
        )

    @attendance_group.command(name="export", description="Download the attendance list as CSV")
    @app_commands.describe(event="Event")
    @app_commands.autocomplete(event=event_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def export(self, interaction: discord.Interaction, event: int) -> None:
        guild, _ = _context(interaction)
        found = await self.load_event(event)
        async with self.bot.db() as session:
            attendance = (
                await session.scalars(
                    select(EventAttendance).where(EventAttendance.event_id == found.id)
                )
            ).all()
        signup_ids = [signup.user_id for signup in found.signups]
        names = {}
        for user_id in {*signup_ids, *(row.user_id for row in attendance)}:
            member = guild.get_member(user_id)
            if member is not None:
                names[user_id] = member.display_name
        rows = attendance_rows(signup_ids, attendance, names)
        data = attendance_csv(rows, self.tz)
        present = sum(1 for row in rows if row.checked_in_at)
        await interaction.response.send_message(
            embed=info_embed(
                f"Attendance: {found.title}",
                f"{present} checked in, {len(signup_ids)} signed up.",
            ),
            file=discord.File(io.BytesIO(data), filename=export_filename(found, self.tz)),
            ephemeral=True,
        )

    # --- buttons -------------------------------------------------------------------------

    async def handle_click(
        self, interaction: discord.Interaction[Any], action: str, event_id: int
    ) -> None:
        _, member = _context(interaction)
        async with self.bot.db() as session:
            event = await session.get(ClubEvent, event_id)
        if (
            event is None
            or interaction.message is None
            or event.message_id != interaction.message.id
            or event.guild_id != self.bot.home_guild_id
        ):
            raise UserFacingError("This event is no longer active.")
        if action == SIGNUP:
            text = await self.toggle_signup(event, member.id)
        elif action == CHECKIN:
            text = await self.check_in(event, member)
        else:
            raise UserFacingError("This event is no longer active.")
        await interaction.response.send_message(embed=success_embed("Done", text), ephemeral=True)
        if action == SIGNUP:
            await self.refreshes.run(event_id, partial(self.refresh_signups, event_id))

    async def toggle_signup(self, event: ClubEvent, user_id: int) -> str:
        """Sign up, or withdraw if already signed up. Returns the reply text."""
        now = self.clock()
        if (
            event.status in (EventStatus.ENDED, EventStatus.CANCELLED)
            or phase(event.start_at, event.end_at, now) is Phase.OVER
        ):
            raise UserFacingError("Sign-ups for this event are closed.")
        async with click_transaction(self.bot.db) as session:
            existing = await session.scalar(
                select(EventSignup).where(
                    EventSignup.event_id == event.id, EventSignup.user_id == user_id
                )
            )
            if existing is not None:
                await session.delete(existing)
                return "You are no longer signed up. You will not get reminders."
            day, hour = reminders_passed(event.start_at, now)
            session.add(
                EventSignup(
                    event_id=event.id,
                    user_id=user_id,
                    signed_up_at=now,
                    reminded_24h=day,
                    reminded_1h=hour,
                )
            )
        if hour:
            return "You are signed up. The event starts soon."
        if day:
            return "You are signed up. You will get a DM 1 hour before the start."
        return "You are signed up. You will get a DM 24 hours and 1 hour before the start."

    async def check_in(self, event: ClubEvent, member: discord.Member) -> str:
        now = self.clock()
        current = phase(event.start_at, event.end_at, now)
        if event.status == EventStatus.CANCELLED or current is not Phase.RUNNING:
            raise UserFacingError("You can check in only while the event is running.")
        async with click_transaction(self.bot.db) as session:
            existing = await session.scalar(
                select(EventAttendance.id).where(
                    EventAttendance.event_id == event.id, EventAttendance.user_id == member.id
                )
            )
            if existing is not None:
                return "You are already checked in."
            session.add(
                EventAttendance(
                    event_id=event.id,
                    user_id=member.id,
                    user_name=member.display_name[:100],
                    checked_in_at=now,
                )
            )
        return "You are checked in. Thanks for coming!"

    # --- background task -----------------------------------------------------------------

    @tasks.loop(seconds=TASK_INTERVAL_SECONDS)
    async def event_task(self) -> None:
        if not self.bot.modules.is_enabled_for(self):
            return
        guild = self.bot.get_guild(self.bot.home_guild_id)
        if guild is None:
            return
        try:
            await self.run_due(guild)
        except Exception as exc:
            # Report and keep the loop running; an exception would stop it for good.
            await report_error(self.bot, exc, "events task")

    @event_task.before_loop
    async def before_event_task(self) -> None:
        await self.bot.wait_until_ready()

    async def run_due(self, guild: discord.Guild) -> None:
        """Everything time-based. All state lives in the database, so work missed while
        the bot was offline is done on the next run."""
        await self.send_reminders(guild)
        await self.update_phases(guild)
        await self.continue_series(guild)
        await self.retry_publishing(guild)

    async def send_reminders(self, guild: discord.Guild) -> int:
        """DM signed-up members 24 h and 1 h before the start. Returns DMs attempted."""
        now = self.clock()
        horizon = now + REMINDER_OFFSETS[Reminder.DAY]
        async with self.bot.db() as session:
            rows = (
                await session.execute(
                    select(EventSignup, ClubEvent)
                    .join(ClubEvent, EventSignup.event_id == ClubEvent.id)
                    .where(
                        ClubEvent.guild_id == guild.id,
                        ClubEvent.status == EventStatus.SCHEDULED,
                        ClubEvent.start_at > now,
                        ClubEvent.start_at <= horizon,
                        or_(
                            EventSignup.reminded_24h.is_(False), EventSignup.reminded_1h.is_(False)
                        ),
                    )
                )
            ).all()
        sent = 0
        for signup, event in rows:
            kind = due_reminder(
                event.start_at, now, sent_day=signup.reminded_24h, sent_hour=signup.reminded_1h
            )
            if kind is None:
                continue
            member = guild.get_member(signup.user_id)
            if member is not None:
                try:
                    await member.send(
                        embed=reminder_embed(event, kind, _jump_url(event)),
                        allowed_mentions=NO_MENTIONS,
                    )
                except discord.HTTPException:
                    log.debug("Could not DM a reminder for event %s", event.id)
                sent += 1
            # Marked even when the DM failed (closed DMs), so it is not retried forever.
            async with self.bot.db() as session, session.begin():
                await session.execute(
                    update(EventSignup)
                    .where(EventSignup.id == signup.id)
                    .values(**reminder_flags(kind))
                )
        return sent

    async def update_phases(self, guild: discord.Guild) -> None:
        """Start and end occurrences: status, Discord scheduled event and buttons."""
        now = self.clock()
        async with self.bot.db() as session:
            events = (
                await session.scalars(
                    select(ClubEvent).where(
                        ClubEvent.guild_id == guild.id,
                        ClubEvent.status.in_((EventStatus.SCHEDULED, EventStatus.ACTIVE)),
                        ClubEvent.start_at <= now,
                    )
                )
            ).all()
        for event in events:
            current = phase(event.start_at, event.end_at, now)
            if current is Phase.RUNNING and event.status == EventStatus.SCHEDULED:
                new_status = EventStatus.ACTIVE
            elif current is Phase.OVER:
                new_status = EventStatus.ENDED
            else:
                continue
            async with self.bot.db() as session, session.begin():
                row = await session.get(ClubEvent, event.id)
                if row is None:
                    continue
                row.status = new_status
                event = row
            await self.sync_scheduled_status(guild, event)
            await self.refresh_message(event)

    async def sync_scheduled_status(self, guild: discord.Guild, event: ClubEvent) -> None:
        scheduled = await self.fetch_scheduled(guild, event)
        if scheduled is None:
            return
        try:
            if (
                event.status == EventStatus.ACTIVE
                and scheduled.status is discord.EventStatus.scheduled
            ):
                await scheduled.start()
            elif event.status == EventStatus.ENDED:
                if scheduled.status is discord.EventStatus.scheduled:
                    await scheduled.start()
                if scheduled.status in (discord.EventStatus.scheduled, discord.EventStatus.active):
                    await scheduled.end()
        except discord.HTTPException as exc:
            log.info("Could not update the scheduled event of %s: HTTP %s", event.id, exc.status)

    async def continue_series(self, guild: discord.Guild) -> None:
        """Create the next occurrence of weekly events that have ended."""
        now = self.clock()
        async with self.bot.db() as session:
            ended = (
                await session.scalars(
                    select(ClubEvent).where(
                        ClubEvent.guild_id == guild.id,
                        ClubEvent.status == EventStatus.ENDED,
                        ClubEvent.weekly.is_(True),
                    )
                )
            ).all()
        for event in ended:
            start_at, end_at = next_occurrence(event.start_at, event.end_at, now, self.tz)
            async with self.bot.db() as session, session.begin():
                row = await session.get(ClubEvent, event.id)
                if row is None or not row.weekly:
                    continue
                row.weekly = False
                new = ClubEvent(
                    guild_id=row.guild_id,
                    title=row.title,
                    description=row.description,
                    location=row.location,
                    voice_channel_id=row.voice_channel_id,
                    start_at=start_at,
                    end_at=end_at,
                    weekly=True,
                    series_id=row.series_id or row.id,
                    channel_id=row.channel_id,
                    created_by=row.created_by,
                )
                session.add(new)
            log.info("Created occurrence %s of weekly event %s", new.id, new.series_id)
            await self.try_publish(guild, new.id)

    async def retry_publishing(self, guild: discord.Guild) -> None:
        """Finish occurrences whose scheduled event or announcement is still missing."""
        now = self.clock()
        async with self.bot.db() as session:
            ids = (
                await session.scalars(
                    select(ClubEvent.id).where(
                        ClubEvent.guild_id == guild.id,
                        ClubEvent.status == EventStatus.SCHEDULED,
                        ClubEvent.start_at > now - PUBLISH_GRACE,
                        or_(ClubEvent.message_id.is_(None), ClubEvent.scheduled_event_id.is_(None)),
                    )
                )
            ).all()
        for event_id in ids:
            await self.try_publish(guild, event_id)

    async def try_publish(self, guild: discord.Guild, event_id: int) -> None:
        try:
            await self.publish(guild, event_id)
        except (discord.HTTPException, UserFacingError) as exc:
            log.warning(
                "Could not publish event %s yet: %s", event_id, getattr(exc, "status", "error")
            )
