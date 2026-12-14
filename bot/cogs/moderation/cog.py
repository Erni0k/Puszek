"""Moderation commands: warnings, timeouts, kicks, bans, cases, purge and locks."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import delete

from bot.cogs.moderation.models import TempBan
from bot.cogs.moderation.service import (
    ACTION_COLOURS,
    ActionResult,
    LockResult,
    ModerationService,
    PurgeFilter,
    as_utc,
    case_fields,
    case_title,
    history_line,
)
from bot.core.cooldowns import user_cooldown
from bot.core.errors import UserFacingError, report_error
from bot.core.modlog import LogChannel
from bot.core.permissions import StaffLevel, ensure_can_act_on, require_staff
from bot.utils.embeds import Colour, Trusted, info_embed, make_embed, success_embed
from bot.utils.time import format_duration, parse_duration

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

EXPIRY_INTERVAL_SECONDS = 60
# Messages scanned by /purge when filters are set; only the newest matches are deleted.
PURGE_SCAN_LIMIT = 500
# Discord cannot bulk delete messages older than this.
BULK_DELETE_MAX_AGE = timedelta(days=14)
HISTORY_LIMIT = 20

Reason = app_commands.Range[str, 1, 500]
LockableChannel = discord.TextChannel | discord.VoiceChannel | discord.ForumChannel
SlowmodeChannel = discord.TextChannel | discord.VoiceChannel | discord.ForumChannel | discord.Thread


def parse_duration_option(text: str) -> timedelta:
    duration = parse_duration(text)
    if duration is None:
        raise UserFacingError("Invalid duration. Use e.g. `30m`, `2h`, `1d12h` or `7d`.")
    return duration


def summarize(result: ActionResult, done: str) -> str:
    """The confirmation sent to the moderator after an action."""
    lines = [f"{done} Case #{result.case.id}."]
    if result.dm_sent is False:
        lines.append("The user could not be notified by DM.")
    if result.escalation is not None:
        escalation = result.escalation.case
        lines.append(
            f"Escalation: {escalation.action} applied automatically (case #{escalation.id})."
        )
    elif result.escalation_error:
        lines.append(f"Escalation failed: {result.escalation_error}")
    return "\n".join(lines)


def protected_channel_ids(bot: PuszekBot) -> set[int]:
    """Channels that hold the audit trail. /purge refuses them, so staff cannot use the bot
    to delete the record of what they did."""
    settings, tickets = bot.settings_store, bot.config.tickets
    ids = {settings.get(f"channels.{kind.value}") for kind in LogChannel}
    ids |= {settings.get("channels.alerts"), tickets.archive_channel, tickets.reports_channel}
    return {int(i) for i in ids if i is not None}


def lock_summary(result: LockResult) -> str:
    text = f"Locked {len(result.changed)} channel(s)."
    if result.failed:
        names = ", ".join(f"<#{c.id}>" for c in result.failed[:10])
        text += f" Could not lock {len(result.failed)}: {names}."
    return text


class Moderation(commands.Cog):
    case_group = app_commands.Group(
        name="case",
        description="View and edit moderation cases",
        guild_only=True,
        default_permissions=discord.Permissions(moderate_members=True),
    )

    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot
        self.service = ModerationService(bot)

    async def cog_load(self) -> None:
        self.expiry_task.start()

    async def cog_unload(self) -> None:
        self.expiry_task.cancel()

    # --- helpers -------------------------------------------------------------------------

    @staticmethod
    def context(interaction: discord.Interaction) -> tuple[discord.Guild, discord.Member]:
        guild = interaction.guild
        actor = interaction.user
        if guild is None or not isinstance(actor, discord.Member):
            raise UserFacingError("This can only be used on the server.")
        return guild, actor

    @staticmethod
    def require_visible(
        channel: discord.abc.GuildChannel | discord.Thread, actor: discord.Member
    ) -> None:
        """Staff can only change channels they can see, e.g. no board channels by ID."""
        if not channel.permissions_for(actor).view_channel:
            raise UserFacingError("You cannot see that channel.")

    @staticmethod
    async def reply(interaction: discord.Interaction, text: str) -> None:
        embed = success_embed("Done", Trusted(text))
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    # --- temporary bans ------------------------------------------------------------------

    @tasks.loop(seconds=EXPIRY_INTERVAL_SECONDS)
    async def expiry_task(self) -> None:
        if not self.bot.modules.is_enabled_for(self):
            return
        guild = self.bot.get_guild(self.bot.home_guild_id)
        if guild is None:
            return
        try:
            lifted = await self.service.expire_tempbans(guild)
        except Exception as exc:
            # Report and keep the loop running; an exception would stop it for good.
            await report_error(self.bot, exc, "moderation tempban task")
            return
        if lifted:
            log.info("Lifted %d expired temporary bans", lifted)

    @expiry_task.before_loop
    async def before_expiry(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User) -> None:
        """A manual unban cancels a pending expiry, so a later ban is not lifted early."""
        if not self.bot.modules.is_enabled_for(self):
            return
        if guild.id != self.bot.home_guild_id:
            return
        async with self.bot.db() as session, session.begin():
            await session.execute(
                delete(TempBan).where(TempBan.guild_id == guild.id, TempBan.user_id == user.id)
            )

    # --- member actions ------------------------------------------------------------------

    @app_commands.command(name="warn", description="Warn a member")
    @app_commands.describe(member="Member to warn", reason="Reason (sent to the member)")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def warn(
        self, interaction: discord.Interaction, member: discord.Member, reason: Reason
    ) -> None:
        guild, actor = self.context(interaction)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.warn(guild, actor, member, reason)
        await self.reply(interaction, summarize(result, f"Warned {member.mention}."))

    @app_commands.command(name="timeout", description="Time out a member")
    @app_commands.describe(
        member="Member to time out",
        duration="How long, e.g. 30m, 2h, 1d (at most 28d)",
        reason="Reason (sent to the member)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: app_commands.Range[str, 1, 20],
        reason: Reason,
    ) -> None:
        guild, actor = self.context(interaction)
        length = parse_duration_option(duration)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.timeout(guild, actor, member, length, reason)
        text = f"Timed out {member.mention} for {format_duration(length)}."
        await self.reply(interaction, summarize(result, text))

    @app_commands.command(name="untimeout", description="Remove a member's timeout")
    @app_commands.describe(member="Member to release", reason="Reason")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def untimeout(
        self, interaction: discord.Interaction, member: discord.Member, reason: Reason
    ) -> None:
        guild, actor = self.context(interaction)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.untimeout(guild, actor, member, reason)
        await self.reply(
            interaction, summarize(result, f"Removed the timeout of {member.mention}.")
        )

    @app_commands.command(name="kick", description="Kick a member")
    @app_commands.describe(member="Member to kick", reason="Reason (sent to the member)")
    @app_commands.guild_only()
    @app_commands.default_permissions(kick_members=True)
    @app_commands.checks.bot_has_permissions(kick_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def kick(
        self, interaction: discord.Interaction, member: discord.Member, reason: Reason
    ) -> None:
        guild, actor = self.context(interaction)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.kick(guild, actor, member, reason)
        await self.reply(interaction, summarize(result, f"Kicked {member.mention}."))

    @app_commands.command(name="ban", description="Ban a user, optionally for a limited time")
    @app_commands.describe(
        user="User to ban (also works for users who are not on the server)",
        reason="Reason (sent to the member)",
        duration="Ban length, e.g. 7d or 2w; leave empty for a permanent ban",
        delete_message_days="Delete the user's messages from the last N days (0-7)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(ban_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def ban(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        reason: Reason,
        duration: app_commands.Range[str, 1, 20] | None = None,
        delete_message_days: app_commands.Range[int, 0, 7] = 0,
    ) -> None:
        guild, actor = self.context(interaction)
        length = parse_duration_option(duration) if duration else None
        await interaction.response.defer(ephemeral=True)
        result = await self.service.ban(
            guild,
            actor,
            user,
            reason,
            duration=length,
            delete_message_days=delete_message_days,
        )
        how_long = f" for {format_duration(length)}" if length else ""
        await self.reply(interaction, summarize(result, f"Banned {user.mention}{how_long}."))

    @app_commands.command(name="unban", description="Unban a user")
    @app_commands.describe(user="User to unban (ID works)", reason="Reason")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(ban_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def unban(
        self, interaction: discord.Interaction, user: discord.User, reason: Reason
    ) -> None:
        guild, actor = self.context(interaction)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.unban(guild, actor, user, reason)
        await self.reply(interaction, summarize(result, f"Unbanned {user.mention}."))

    @app_commands.command(
        name="softban", description="Kick a member and delete their recent messages"
    )
    @app_commands.describe(
        member="Member to softban",
        reason="Reason (sent to the member)",
        delete_message_days="Delete messages from the last N days (1-7)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(ban_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def softban(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: Reason,
        delete_message_days: app_commands.Range[int, 1, 7] = 1,
    ) -> None:
        guild, actor = self.context(interaction)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.softban(
            guild, actor, member, reason, delete_message_days=delete_message_days
        )
        await self.reply(interaction, summarize(result, f"Softbanned {member.mention}."))

    # --- cases ---------------------------------------------------------------------------

    @case_group.command(name="view", description="Show a moderation case")
    @app_commands.describe(number="Case number")
    @require_staff(StaffLevel.MODERATOR)
    async def case_view(
        self, interaction: discord.Interaction, number: app_commands.Range[int, 1]
    ) -> None:
        case = await self.service.get_case(number)
        if case is None:
            raise UserFacingError(f"Case #{number} does not exist.")
        embed = make_embed(
            case_title(case),
            fields=case_fields(case),
            colour=ACTION_COLOURS.get(case.action, Colour.INFO),
            timestamp=False,
        )
        embed.timestamp = as_utc(case.created_at)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @case_group.command(name="edit", description="Change the reason of a moderation case")
    @app_commands.describe(number="Case number", reason="New reason")
    @require_staff(StaffLevel.MODERATOR)
    async def case_edit(
        self,
        interaction: discord.Interaction,
        number: app_commands.Range[int, 1],
        reason: Reason,
    ) -> None:
        guild, actor = self.context(interaction)
        case = await self.service.get_case(number)
        if case is None:
            raise UserFacingError(f"Case #{number} does not exist.")
        # Staff must not rewrite cases about themselves or their superiors.
        subject = guild.get_member(case.user_id) or discord.Object(id=case.user_id)
        ensure_can_act_on(actor, subject, guild.me)
        old_reason = case.reason
        case = await self.service.edit_reason(number, reason, actor.id)
        await self.bot.modlog.send(
            LogChannel.MOD,
            title=f"Case #{case.id} edited",
            fields=[
                ("Editor", Trusted(actor.mention), True),
                ("Old reason", old_reason, False),
                ("New reason", reason, False),
            ],
        )
        await self.reply(interaction, f"Updated the reason of case #{case.id}.")

    @app_commands.command(name="history", description="Show a user's moderation history")
    @app_commands.describe(user="User to look up")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def history(self, interaction: discord.Interaction, user: discord.User) -> None:
        cases = await self.service.cases_for(user.id, HISTORY_LIMIT)
        counts = await self.service.action_counts(user.id)
        window = self.bot.config.moderation.escalation_window_days
        recent = await self.service.count_warns(
            user.id, self.service.clock() - timedelta(days=window)
        )
        if not cases:
            embed = info_embed(f"History of {user}", "No cases.")
        else:
            totals = ", ".join(f"{action}: {count}" for action, count in sorted(counts.items()))
            lines = "\n".join(history_line(case) for case in cases)
            embed = info_embed(
                f"History of {user}",
                Trusted(lines),
                fields=[
                    ("Totals", totals, False),
                    (f"Warnings in the last {window} days", Trusted(str(recent)), True),
                ],
                footer=f"Newest {len(cases)} cases. Use /case view for details.",
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="note", description="Add a staff-only note to a user")
    @app_commands.describe(user="User the note is about", text="Note (only staff can see it)")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @require_staff(StaffLevel.MODERATOR)
    async def note(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        text: app_commands.Range[str, 1, 1000],
    ) -> None:
        guild, actor = self.context(interaction)
        result = await self.service.note(guild, actor, user, text)
        await self.reply(interaction, f"Added a note to {user.mention}. Case #{result.case.id}.")

    # --- channels ------------------------------------------------------------------------

    @app_commands.command(name="purge", description="Delete recent messages in this channel")
    @app_commands.describe(
        amount="How many messages to delete (1-100)",
        user="Only messages from this user",
        bots="Only messages from bots",
        links="Only messages with links",
        attachments="Only messages with attachments",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.bot_has_permissions(manage_messages=True, read_message_history=True)
    @require_staff(StaffLevel.MODERATOR)
    @user_cooldown(2, 10)
    async def purge(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 100],
        user: discord.User | None = None,
        bots: bool = False,
        links: bool = False,
        attachments: bool = False,
    ) -> None:
        _, actor = self.context(interaction)
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel | discord.VoiceChannel | discord.Thread):
            raise UserFacingError("Messages cannot be purged in this channel.")
        parent_id = channel.parent_id if isinstance(channel, discord.Thread) else None
        if {channel.id, parent_id} & protected_channel_ids(self.bot):
            raise UserFacingError("Messages in log channels cannot be purged.")
        flt = PurgeFilter(
            user_id=user.id if user else None, bots=bots, links=links, attachments=attachments
        )
        matched = 0

        def check(message: discord.Message) -> bool:
            nonlocal matched
            if matched >= amount or not flt.matches(message):
                return False
            matched += 1
            return True

        await interaction.response.defer(ephemeral=True)
        deleted = await channel.purge(
            limit=PURGE_SCAN_LIMIT if flt.active else amount,
            check=check,
            after=discord.utils.utcnow() - BULK_DELETE_MAX_AGE,
            reason=f"Purge by {actor}",
        )
        await self.bot.modlog.send(
            LogChannel.MOD,
            title="Messages purged",
            fields=[
                ("Channel", Trusted(f"<#{channel.id}>"), True),
                ("Moderator", Trusted(actor.mention), True),
                ("Deleted", Trusted(str(len(deleted))), True),
                ("Filters", Trusted(flt.describe()), False),
            ],
        )
        await self.reply(interaction, f"Deleted {len(deleted)} message(s).")

    @app_commands.command(name="slowmode", description="Set slowmode for a channel")
    @app_commands.describe(
        seconds="Delay between messages in seconds (0 turns slowmode off, at most 21600)",
        channel="Channel to change (defaults to this one)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    @require_staff(StaffLevel.MODERATOR)
    async def slowmode(
        self,
        interaction: discord.Interaction,
        seconds: app_commands.Range[int, 0, 21600],
        channel: SlowmodeChannel | None = None,
    ) -> None:
        _, actor = self.context(interaction)
        target = channel or interaction.channel
        if not isinstance(
            target,
            discord.TextChannel | discord.VoiceChannel | discord.ForumChannel | discord.Thread,
        ):
            raise UserFacingError("Slowmode cannot be set for this channel.")
        self.require_visible(target, actor)
        await target.edit(slowmode_delay=seconds, reason=f"Slowmode by {actor}")
        state = f"{seconds}s" if seconds else "off"
        await self.bot.modlog.send(
            LogChannel.MOD,
            title="Slowmode changed",
            fields=[
                ("Channel", Trusted(f"<#{target.id}>"), True),
                ("Moderator", Trusted(actor.mention), True),
                ("Slowmode", Trusted(state), True),
            ],
        )
        await self.reply(interaction, f"Slowmode in <#{target.id}> is now {state}.")

    @app_commands.command(name="lock", description="Stop members from writing in a channel")
    @app_commands.describe(channel="Channel to lock (defaults to this one)", reason="Reason")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @require_staff(StaffLevel.MODERATOR)
    async def lock(
        self,
        interaction: discord.Interaction,
        reason: Reason,
        channel: LockableChannel | None = None,
    ) -> None:
        _, actor = self.context(interaction)
        target = channel or interaction.channel
        if not isinstance(
            target, discord.TextChannel | discord.VoiceChannel | discord.ForumChannel
        ):
            raise UserFacingError("Only text, voice and forum channels can be locked.")
        self.require_visible(target, actor)
        await interaction.response.defer(ephemeral=True)
        await self.service.lock_channel(target, actor, reason)
        await self.reply(interaction, f"Locked <#{target.id}>.")

    @app_commands.command(name="unlock", description="Undo /lock on a channel")
    @app_commands.describe(channel="Channel to unlock (defaults to this one)", reason="Reason")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @require_staff(StaffLevel.MODERATOR)
    async def unlock(
        self,
        interaction: discord.Interaction,
        reason: Reason,
        channel: LockableChannel | None = None,
    ) -> None:
        _, actor = self.context(interaction)
        target = channel or interaction.channel
        if not isinstance(
            target, discord.TextChannel | discord.VoiceChannel | discord.ForumChannel
        ):
            raise UserFacingError("Only text, voice and forum channels can be unlocked.")
        self.require_visible(target, actor)
        await interaction.response.defer(ephemeral=True)
        await self.service.unlock_channel(target, actor, reason)
        await self.reply(interaction, f"Unlocked <#{target.id}>.")

    @app_commands.command(name="lockdown", description="Lock every public channel")
    @app_commands.describe(reason="Reason")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @require_staff(StaffLevel.MODERATOR)
    @user_cooldown(1, 30)
    async def lockdown(self, interaction: discord.Interaction, reason: Reason) -> None:
        guild, actor = self.context(interaction)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.lockdown(guild, reason=reason, actor=actor)
        await self.reply(interaction, lock_summary(result) + " Use /unlockdown to undo.")

    @app_commands.command(name="unlockdown", description="Lift the server lockdown")
    @app_commands.describe(reason="Reason")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @require_staff(StaffLevel.MODERATOR)
    @user_cooldown(1, 30)
    async def unlockdown(self, interaction: discord.Interaction, reason: Reason) -> None:
        guild, actor = self.context(interaction)
        await interaction.response.defer(ephemeral=True)
        result = await self.service.unlockdown(guild, reason=reason, actor=actor)
        text = f"Restored {result.restored} permission overwrite(s)."
        if result.gone:
            text += f" {result.gone} belonged to deleted channels or roles."
        if result.failed:
            text += f" {result.failed} could not be restored; run /unlockdown again to retry."
        await self.reply(interaction, text)
