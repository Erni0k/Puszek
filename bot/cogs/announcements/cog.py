"""Announcements (modal, preview, role ping, scheduling) and button polls."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import delete, func, select

from bot.cogs.announcements.logic import (
    MAX_OPTIONS,
    POLL_TEMPLATE,
    announcement_embed,
    announcement_mentions,
    dump_options,
    load_options,
    open_poll_embed,
    parse_poll_options,
    ping_content,
    ping_role_problem,
    ping_warning,
    poll_custom_id,
    results_embed,
    tally,
    validate_poll_duration,
    validate_schedule,
    vote_change,
)
from bot.cogs.announcements.models import Poll, PollVote, ScheduledAnnouncement
from bot.core.clicks import click_transaction
from bot.core.cooldowns import CooldownView, ModuleModal
from bot.core.errors import (
    ModuleDisabledError,
    UserFacingError,
    handle_interaction_error,
    report_error,
)
from bot.core.modlog import LogChannel
from bot.core.permissions import StaffLevel, require_staff, staff_level
from bot.utils.coalesce import Coalescer
from bot.utils.embeds import Colour, Trusted, escape_user_text, info_embed, success_embed
from bot.utils.time import (
    DateTimeError,
    as_utc,
    discord_timestamp,
    parse_duration,
    parse_local_datetime,
)

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

TASK_INTERVAL_SECONDS = 30
POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
NO_MENTIONS = discord.AllowedMentions.none()
PREVIEW_TIMEOUT_SECONDS = 900
LIST_LIMIT = 20

Clock = Callable[[], datetime]
PostChannel = discord.TextChannel | discord.Thread


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _context(interaction: discord.Interaction[Any]) -> tuple[discord.Guild, discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.guild, interaction.user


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


@dataclass(slots=True)
class Draft:
    """An announcement between the modal and the Send button."""

    author_id: int
    channel_id: int
    role_id: int | None
    send_at: datetime | None
    title: str | None = None
    content: str = ""


# --- announcement UI ---------------------------------------------------------------------


class AnnouncementModal(ModuleModal):
    def __init__(self, cog: Announcements, draft: Draft) -> None:
        super().__init__(title="New announcement", timeout=PREVIEW_TIMEOUT_SECONDS)
        self.cog = cog
        self.draft = draft
        self.title_input: discord.ui.TextInput[AnnouncementModal] = discord.ui.TextInput(
            label="Title (optional)", required=False, max_length=256
        )
        self.content_input: discord.ui.TextInput[AnnouncementModal] = discord.ui.TextInput(
            label="Content", style=discord.TextStyle.paragraph, max_length=4000
        )
        self.add_item(self.title_input)
        self.add_item(self.content_input)

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        if not await super().interaction_check(interaction):
            return False
        return interaction.user.id == self.draft.author_id

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        self.draft.title = self.title_input.value.strip() or None
        self.draft.content = self.content_input.value.strip()
        if not self.draft.content:
            raise UserFacingError("The announcement cannot be empty.")
        await self.cog.show_preview(interaction, self.draft)


class PreviewView(CooldownView):
    """Send or cancel the previewed announcement. Only its author can press the buttons."""

    def __init__(self, cog: Announcements, draft: Draft) -> None:
        super().__init__(timeout=PREVIEW_TIMEOUT_SECONDS)
        self.cog = cog
        self.draft = draft
        self.send_button.label = "Schedule" if draft.send_at else "Send"

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        if not await super().interaction_check(interaction):
            return False
        return interaction.user.id == self.draft.author_id

    @discord.ui.button(label="Send", style=discord.ButtonStyle.success)
    async def send_button(
        self, interaction: discord.Interaction[Any], button: discord.ui.Button[PreviewView]
    ) -> None:
        text = await self.cog.confirm(interaction, self.draft)
        self.stop()
        await interaction.response.edit_message(
            content=None, embed=success_embed("Announcement", Trusted(text)), view=None
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel_button(
        self, interaction: discord.Interaction[Any], button: discord.ui.Button[PreviewView]
    ) -> None:
        self.stop()
        await interaction.response.edit_message(
            content=None, embed=info_embed("Announcement discarded"), view=None
        )


# --- poll UI -----------------------------------------------------------------------------


class PollView(CooldownView):
    """The view of a posted poll. Its items are dynamic, so it is never registered."""

    def __init__(self) -> None:
        super().__init__(timeout=None)


def build_poll_view(poll_id: int, options: list[str], *, disabled: bool = False) -> PollView:
    view = PollView()
    for index, option in enumerate(options[:MAX_OPTIONS]):
        view.add_item(PollButton(poll_id, index, label=option, disabled=disabled))
    return view


class PollButton(discord.ui.DynamicItem[discord.ui.Button], template=POLL_TEMPLATE):
    def __init__(
        self, poll_id: int, option: int, *, label: str | None = None, disabled: bool = False
    ) -> None:
        super().__init__(
            discord.ui.Button(
                style=discord.ButtonStyle.secondary,
                label=(label or str(option + 1))[:80],
                custom_id=poll_custom_id(poll_id, option),
                disabled=disabled,
                row=option // 5,
            )
        )
        self.poll_id = poll_id
        self.option = option

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction[Any],
        item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> PollButton:
        return cls(int(match["poll"]), int(match["option"]))

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        """Same checks as a CooldownView and the global error handler, since dynamic items
        bypass a registered view."""
        try:
            if not await PollView().interaction_check(interaction):
                return
            cog = interaction.client.get_cog("Announcements")  # type: ignore[attr-defined]
            if cog is None:
                raise ModuleDisabledError("announcements")
            await cog.vote(interaction, self.poll_id, self.option)
        except Exception as exc:
            await handle_interaction_error(interaction, exc)


# --- cog ---------------------------------------------------------------------------------


class Announcements(commands.Cog):
    scheduled_group = app_commands.Group(
        name="announcements",
        description="Scheduled announcements",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )
    poll_group = app_commands.Group(
        name="poll",
        description="Polls with buttons",
        guild_only=True,
        default_permissions=discord.Permissions(manage_messages=True),
    )

    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock
        self.refreshes = Coalescer()
        # Keeps a late vote refresh from overwriting the results of a poll
        self.poll_edits = asyncio.Lock()

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(PollButton)
        self.announcement_task.start()

    async def cog_unload(self) -> None:
        self.announcement_task.cancel()
        self.bot.remove_dynamic_items(PollButton)

    # --- /announce -----------------------------------------------------------------------

    @app_commands.command(name="announce", description="Write an announcement with a preview")
    @app_commands.describe(
        channel="Where to post it",
        ping="Role to ping (only this role is notified)",
        schedule="Post later, e.g. 2026-12-10 18:00 (Europe/Warsaw time)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @require_staff(StaffLevel.ADMIN)
    async def announce(
        self,
        interaction: discord.Interaction,
        channel: PostChannel,
        ping: discord.Role | None = None,
        schedule: app_commands.Range[str, 1, 40] | None = None,
    ) -> None:
        guild, actor = _context(interaction)
        check_post_channel(channel, guild, actor)
        if ping is not None:
            problem = ping_role_problem(ping)
            if problem:
                raise UserFacingError(problem)
        send_at = None
        if schedule is not None:
            try:
                send_at = parse_local_datetime(schedule, self.bot.config.tz)
            except DateTimeError as exc:
                raise UserFacingError(str(exc)) from None
            validate_schedule(send_at, self.clock())
        draft = Draft(
            author_id=actor.id,
            channel_id=channel.id,
            role_id=ping.id if ping else None,
            send_at=send_at,
        )
        await interaction.response.send_modal(AnnouncementModal(self, draft))

    async def show_preview(self, interaction: discord.Interaction[Any], draft: Draft) -> None:
        guild, _ = _context(interaction)
        lines = [f"**Preview.** Channel: <#{draft.channel_id}>"]
        if draft.role_id is not None:
            lines.append(f"Ping: <@&{draft.role_id}> (only this role)")
            role = guild.get_role(draft.role_id)
            if role is not None:
                warning = ping_warning(role, guild.me.guild_permissions.mention_everyone)
                if warning:
                    lines.append(f"⚠️ {warning}")
        if draft.send_at is not None:
            lines.append(f"Scheduled for {discord_timestamp(draft.send_at, 'F')}")
        await interaction.response.send_message(
            content="\n".join(lines),
            embed=announcement_embed(draft.title, draft.content),
            view=PreviewView(self, draft),
            allowed_mentions=NO_MENTIONS,
            ephemeral=True,
        )

    async def confirm(self, interaction: discord.Interaction[Any], draft: Draft) -> str:
        """Post or schedule the draft. Returns the text for the author."""
        guild, actor = _context(interaction)
        # The author's level and the channel may have changed since the preview.
        if staff_level(actor, self.bot.config.roles) < StaffLevel.ADMIN:
            raise UserFacingError("You need the admin staff level to use this.")
        channel = check_post_channel(guild.get_channel_or_thread(draft.channel_id), guild, actor)
        if draft.send_at is not None:
            if draft.send_at <= self.clock():
                raise UserFacingError("The scheduled time has passed. Run /announce again.")
            async with self.bot.db() as session, session.begin():
                row = ScheduledAnnouncement(
                    guild_id=guild.id,
                    channel_id=channel.id,
                    role_id=draft.role_id,
                    title=draft.title,
                    content=draft.content,
                    send_at=draft.send_at,
                    created_by=actor.id,
                )
                session.add(row)
            return (
                f"Scheduled as `#{row.id}` for {discord_timestamp(draft.send_at, 'F')} in "
                f"{channel.mention}. Cancel with `/announcements cancel`."
            )
        message = await self.post(channel, draft.title, draft.content, draft.role_id)
        return f"Posted: {message.jump_url}"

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

    # --- /announcements ------------------------------------------------------------------

    @scheduled_group.command(name="list", description="List scheduled announcements")
    @require_staff(StaffLevel.ADMIN)
    async def list_scheduled(self, interaction: discord.Interaction) -> None:
        async with self.bot.db() as session:
            rows = (
                await session.scalars(
                    select(ScheduledAnnouncement)
                    .where(
                        ScheduledAnnouncement.guild_id == self.bot.home_guild_id,
                        ScheduledAnnouncement.sent_at.is_(None),
                        ScheduledAnnouncement.failed.is_(False),
                    )
                    .order_by(ScheduledAnnouncement.send_at)
                    .limit(LIST_LIMIT)
                )
            ).all()
        lines = []
        for row in rows:
            title = escape_user_text(row.title or row.content[:60])
            lines.append(
                f"`#{row.id}` {discord_timestamp(row.send_at, 'f')} in <#{row.channel_id}>: {title}"
            )
        await interaction.response.send_message(
            embed=info_embed(
                "Scheduled announcements", Trusted("\n".join(lines) or "Nothing scheduled.")
            ),
            ephemeral=True,
        )

    @scheduled_group.command(name="cancel", description="Cancel a scheduled announcement")
    @app_commands.describe(number="Number from /announcements list")
    @require_staff(StaffLevel.ADMIN)
    async def cancel_scheduled(self, interaction: discord.Interaction, number: int) -> None:
        async with self.bot.db() as session, session.begin():
            result = await session.execute(
                delete(ScheduledAnnouncement).where(
                    ScheduledAnnouncement.id == number,
                    ScheduledAnnouncement.guild_id == self.bot.home_guild_id,
                    ScheduledAnnouncement.sent_at.is_(None),
                )
            )
        if not result.rowcount:
            raise UserFacingError("There is no pending announcement with that number.")
        await interaction.response.send_message(
            embed=success_embed("Cancelled", f"Scheduled announcement #{number} was cancelled."),
            ephemeral=True,
        )

    # --- /poll ---------------------------------------------------------------------------

    @poll_group.command(name="create", description="Start a poll with buttons")
    @app_commands.describe(
        question="The question",
        options="2-10 options separated by |, e.g. Monday | Wednesday | Friday",
        duration="How long it runs, e.g. 30m, 2h, 1d (at most 30 days)",
        anonymous="Hide who voted for what (votes are deleted when it closes)",
        channel="Channel (default: this one)",
    )
    @require_staff(StaffLevel.MODERATOR)
    async def poll_create(
        self,
        interaction: discord.Interaction,
        question: app_commands.Range[str, 1, 256],
        options: app_commands.Range[str, 3, 1000],
        duration: app_commands.Range[str, 1, 20],
        anonymous: bool = False,
        channel: PostChannel | None = None,
    ) -> None:
        guild, actor = _context(interaction)
        target = check_post_channel(channel or interaction.channel, guild, actor)
        choices = parse_poll_options(options)
        length = validate_poll_duration(parse_duration(duration))
        ends_at = self.clock() + length
        await interaction.response.defer(ephemeral=True)
        async with self.bot.db() as session, session.begin():
            poll = Poll(
                guild_id=guild.id,
                channel_id=target.id,
                created_by=actor.id,
                question=question,
                options=dump_options(choices),
                anonymous=anonymous,
                ends_at=ends_at,
            )
            session.add(poll)
        try:
            message = await target.send(
                embed=open_poll_embed(
                    question, choices, anonymous=anonymous, ends_at=ends_at, total=0
                ),
                view=build_poll_view(poll.id, choices),
                allowed_mentions=NO_MENTIONS,
            )
        except discord.HTTPException:
            async with self.bot.db() as session, session.begin():
                await session.execute(delete(Poll).where(Poll.id == poll.id))
            raise UserFacingError("The poll could not be posted.") from None
        async with self.bot.db() as session, session.begin():
            row = await session.get(Poll, poll.id)
            if row is not None:
                row.message_id = message.id
        await interaction.followup.send(
            embed=success_embed("Poll started", Trusted(f"Poll `#{poll.id}`: {message.jump_url}")),
            ephemeral=True,
        )

    @poll_group.command(name="close", description="Close a poll now and show the results")
    @app_commands.describe(number="Poll number (shown when it was created)")
    @require_staff(StaffLevel.MODERATOR)
    async def poll_close(self, interaction: discord.Interaction, number: int) -> None:
        async with self.bot.db() as session:
            poll = await session.get(Poll, number)
        if poll is None or poll.guild_id != self.bot.home_guild_id:
            raise UserFacingError("There is no poll with that number.")
        if poll.closed:
            raise UserFacingError("That poll is already closed.")
        await interaction.response.defer(ephemeral=True)
        await self.close_poll(poll.id)
        await interaction.followup.send(
            embed=success_embed("Poll closed", f"Poll #{poll.id} was closed."), ephemeral=True
        )

    # --- voting --------------------------------------------------------------------------

    async def vote(self, interaction: discord.Interaction[Any], poll_id: int, option: int) -> None:
        _, member = _context(interaction)
        async with self.bot.db() as session:
            poll = await session.get(Poll, poll_id)
        if (
            poll is None
            or interaction.message is None
            or poll.message_id != interaction.message.id
            or poll.guild_id != self.bot.home_guild_id
        ):
            raise UserFacingError("This poll is no longer active.")
        options = load_options(poll.options)
        if not 0 <= option < len(options):
            raise UserFacingError("This poll is out of date.")
        text = await self.record_vote(poll, member.id, option)
        await interaction.response.send_message(embed=success_embed("Vote", text), ephemeral=True)
        await self.refreshes.run(poll.id, partial(self.refresh_open_poll, poll.id))

    async def record_vote(self, poll: Poll, user_id: int, option: int) -> str:
        """Store the click. Returns the reply text."""
        if poll.closed or self.clock() >= as_utc(poll.ends_at):
            raise UserFacingError("This poll is closed.")
        options = load_options(poll.options)
        async with click_transaction(self.bot.db) as session:
            existing = await session.scalar(
                select(PollVote).where(PollVote.poll_id == poll.id, PollVote.user_id == user_id)
            )
            new = vote_change(existing.option if existing else None, option)
            if new is None:
                if existing is not None:
                    await session.delete(existing)
                return "Your vote was removed."
            if existing is None:
                session.add(PollVote(poll_id=poll.id, user_id=user_id, option=new))
            else:
                existing.option = new
                existing.voted_at = self.clock()
        return f"You voted for: {options[new]}"

    async def vote_count(self, poll_id: int) -> int:
        async with self.bot.db() as session:
            return (
                await session.scalar(
                    select(func.count()).select_from(PollVote).where(PollVote.poll_id == poll_id)
                )
            ) or 0

    def poll_message(self, poll: Poll) -> discord.PartialMessage | None:
        if poll.message_id is None:
            return None
        channel = self.bot.get_channel(poll.channel_id)
        if not isinstance(channel, PostChannel):
            return None
        return channel.get_partial_message(poll.message_id)

    async def refresh_open_poll(self, poll_id: int) -> None:
        async with self.poll_edits:
            async with self.bot.db() as session:
                poll = await session.get(Poll, poll_id)
            if poll is None or poll.closed:
                return  # closed since the vote: the results must stay
            message = self.poll_message(poll)
            if message is None:
                return
            total = await self.vote_count(poll.id)
            try:
                await message.edit(
                    embed=open_poll_embed(
                        poll.question,
                        load_options(poll.options),
                        anonymous=poll.anonymous,
                        ends_at=poll.ends_at,
                        total=total,
                    )
                )
            except discord.HTTPException as exc:
                log.info("Could not update poll %s: HTTP %s", poll.id, exc.status)

    async def close_poll(self, poll_id: int) -> list[int] | None:
        """Count the votes, store the results and show them. Returns the counts, or
        ``None`` if the poll was already closed."""
        now = self.clock()
        async with self.bot.db() as session, session.begin():
            poll = await session.get(Poll, poll_id)
            if poll is None or poll.closed:
                return None
            options = load_options(poll.options)
            votes = (
                await session.execute(
                    select(PollVote.user_id, PollVote.option)
                    .where(PollVote.poll_id == poll.id)
                    .order_by(PollVote.voted_at)
                )
            ).all()
            counts = tally((vote.option for vote in votes), len(options))
            voters: dict[int, list[int]] = {}
            if not poll.anonymous:
                for vote in votes:
                    voters.setdefault(vote.option, []).append(vote.user_id)
            else:
                await session.execute(delete(PollVote).where(PollVote.poll_id == poll.id))
            poll.closed = True
            poll.results = json.dumps(counts)
        message = self.poll_message(poll)
        if message is not None:
            try:
                async with self.poll_edits:
                    await message.edit(
                        embed=results_embed(
                            poll.question,
                            options,
                            counts,
                            anonymous=poll.anonymous,
                            closed_at=now,
                            voters=voters,
                        ),
                        view=build_poll_view(poll.id, options, disabled=True),
                    )
            except discord.HTTPException as exc:
                log.info("Could not show the results of poll %s: HTTP %s", poll.id, exc.status)
        return counts

    # --- background task -----------------------------------------------------------------

    @tasks.loop(seconds=TASK_INTERVAL_SECONDS)
    async def announcement_task(self) -> None:
        if not self.bot.modules.is_enabled_for(self):
            return
        guild = self.bot.get_guild(self.bot.home_guild_id)
        if guild is None:
            return
        try:
            await self.run_due(guild)
        except Exception as exc:
            # Report and keep the loop running; an exception would stop it for good.
            await report_error(self.bot, exc, "announcements task")

    @announcement_task.before_loop
    async def before_announcement_task(self) -> None:
        await self.bot.wait_until_ready()

    async def run_due(self, guild: discord.Guild) -> None:
        """Post due announcements and close due polls. Both are stored in the database,
        so anything that came due while the bot was offline is done after a restart."""
        await self.send_scheduled(guild)
        await self.close_due_polls(guild)

    async def send_scheduled(self, guild: discord.Guild) -> int:
        now = self.clock()
        async with self.bot.db() as session:
            rows = (
                await session.scalars(
                    select(ScheduledAnnouncement)
                    .where(
                        ScheduledAnnouncement.guild_id == guild.id,
                        ScheduledAnnouncement.sent_at.is_(None),
                        ScheduledAnnouncement.failed.is_(False),
                        ScheduledAnnouncement.send_at <= now,
                    )
                    .order_by(ScheduledAnnouncement.send_at)
                )
            ).all()
        sent = 0
        for row in rows:
            message_id = None
            reason = None
            try:
                channel = check_post_channel(guild.get_channel_or_thread(row.channel_id), guild)
                message = await self.post(channel, row.title, row.content, row.role_id)
                message_id = message.id
            except UserFacingError as exc:
                reason = str(exc)
            except discord.HTTPException as exc:
                reason = f"Discord refused the message (HTTP {exc.status})."
            async with self.bot.db() as session, session.begin():
                stored = await session.get(ScheduledAnnouncement, row.id)
                if stored is None:
                    continue
                if message_id is not None:
                    stored.sent_at = now
                    stored.message_id = message_id
                    sent += 1
                else:
                    stored.failed = True
            if reason is not None:
                await self.bot.modlog.send(
                    LogChannel.MOD,
                    title="Scheduled announcement not posted",
                    description=f"Announcement #{row.id}: {reason}",
                    colour=Colour.WARNING,
                )
        return sent

    async def close_due_polls(self, guild: discord.Guild) -> int:
        now = self.clock()
        async with self.bot.db() as session:
            ids = (
                await session.scalars(
                    select(Poll.id).where(
                        Poll.guild_id == guild.id, Poll.closed.is_(False), Poll.ends_at <= now
                    )
                )
            ).all()
        closed = 0
        for poll_id in ids:
            if await self.close_poll(poll_id) is not None:
                closed += 1
        return closed


__all__ = ["Announcements", "Draft", "PollButton", "build_poll_view", "check_post_channel"]
