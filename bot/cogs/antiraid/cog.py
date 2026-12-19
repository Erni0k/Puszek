"""Anti-raid and anti-nuke: join spikes trigger a lockdown, mass destructive actions
cost the actor their roles, and bots, webhooks and Administrator grants raise alerts.
Also takes a daily backup of the server structure that the owner can restore."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.cogs.antiraid import backup as bk
from bot.cogs.antiraid.detectors import (
    DESTRUCTIVE_ACTIONS,
    ActionLimiter,
    JoinSpikeDetector,
    is_trusted,
    security_alert,
)
from bot.cogs.moderation import get_moderation
from bot.core.cooldowns import CooldownView, user_cooldown
from bot.core.errors import UserFacingError, report_error
from bot.core.permissions import StaffLevel, require_staff
from bot.utils.embeds import (
    Colour,
    Field,
    Trusted,
    bullet_list,
    info_embed,
    make_embed,
    success_embed,
    truncate,
    warning_embed,
)

if TYPE_CHECKING:
    from bot.config import AntiraidConfig
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

PREVIEW_LINES = 20
CONFIRM_TIMEOUT_SECONDS = 120


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def removable_roles(member: discord.Member, bot_member: discord.Member) -> list[discord.Role]:
    """Roles the bot can take from ``member``: not @everyone, not managed and below the
    bot's highest role."""
    return [
        role
        for role in member.roles
        if not role.is_default() and not role.managed and role < bot_member.top_role
    ]


class RestoreView(CooldownView):
    """Confirm or cancel a restore. Only the server owner who asked can press it."""

    def __init__(self, cog: Antiraid, owner_id: int, name: str) -> None:
        super().__init__(timeout=CONFIRM_TIMEOUT_SECONDS)
        self.cog = cog
        self.owner_id = owner_id
        self.name = name

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        if interaction.user.id != self.owner_id:
            raise UserFacingError("Only the server owner who started the restore can confirm.")
        return await super().interaction_check(interaction)

    @discord.ui.button(label="Restore", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction[Any], _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(view=None)
        await self.cog.run_restore(interaction, self.name)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction[Any], _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(embed=info_embed("Restore cancelled"), view=None)


class Antiraid(commands.Cog):
    backup_group = app_commands.Group(
        name="backup",
        description="Server structure backups",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(
        self,
        bot: PuszekBot,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], dt.datetime] = _utcnow,
    ) -> None:
        self.bot = bot
        self.now = now
        self.joins = JoinSpikeDetector(clock)
        self.nuke = ActionLimiter(clock)
        self._restore_lock = asyncio.Lock()

    @property
    def options(self) -> AntiraidConfig:
        return self.bot.config.antiraid

    async def cog_load(self) -> None:
        hour = self.options.backup_hour_utc
        self.backup_task.change_interval(time=dt.time(hour=hour, tzinfo=dt.UTC))
        self.backup_task.start()

    async def cog_unload(self) -> None:
        self.backup_task.cancel()

    def active(self, guild: discord.Guild | None) -> bool:
        return (
            guild is not None
            and guild.id == self.bot.home_guild_id
            and self.bot.modules.is_enabled_for(self)
        )

    # --- alerts --------------------------------------------------------------------------

    def alert_channel(self) -> discord.TextChannel | discord.Thread | None:
        settings = self.bot.settings_store
        channel_id = settings.get("channels.alerts") or settings.get("channels.mod_log")
        if channel_id is None:
            return None
        channel = self.bot.get_channel(int(channel_id))
        if not isinstance(channel, discord.TextChannel | discord.Thread):
            return None
        return channel if channel.guild.id == self.bot.home_guild_id else None

    async def alert(
        self,
        title: str,
        fields: list[Field],
        colour: discord.Colour = Colour.ERROR,
        *,
        ping: bool = True,
    ) -> None:
        """Post an alert for the board. Pings ``roles.board`` when ``ping`` and
        ``ping_board`` are on: the only messages that override the global no-role-ping
        rule."""
        channel = self.alert_channel()
        if channel is None:
            log.warning("Security alert not posted (no alert channel): %s", title)
            return
        embed = make_embed(title, colour=colour, fields=fields)
        board = self.bot.config.roles.board if ping and self.options.ping_board else []
        content = " ".join(f"<@&{role_id}>" for role_id in board) or None
        mentions = discord.AllowedMentions(
            everyone=False, users=False, roles=[discord.Object(r) for r in board]
        )
        try:
            await channel.send(content=content, embed=embed, allowed_mentions=mentions)
        except discord.HTTPException as exc:
            log.warning("Could not post a security alert: HTTP %s", exc.status)

    # --- anti-raid -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not self.active(member.guild):
            return
        settings = self.bot.settings_store
        count = int(settings.get("thresholds.raid_join_count"))
        window = int(settings.get("thresholds.raid_join_window_seconds"))
        raiders = self.joins.record(member.id, count=count, window=window)
        if raiders is None:
            return
        await self.handle_raid(member.guild, raiders, count, window)

    async def handle_raid(
        self, guild: discord.Guild, raiders: list[int], count: int, window: int
    ) -> None:
        reason = f"Automatic: {len(raiders)} joins in {window} s"
        status = "Lockdown is off (antiraid.auto_lockdown)."
        if self.options.auto_lockdown:
            service = get_moderation(self.bot)
            if service is None:
                status = "No lockdown: the moderation module is disabled."
            else:
                try:
                    result = await service.lockdown(guild, reason=reason)
                except UserFacingError as exc:
                    status = f"No lockdown: {exc}"
                except discord.HTTPException as exc:
                    status = f"No lockdown: Discord refused it (HTTP {exc.status})."
                else:
                    status = (
                        f"Server locked down ({len(result.changed)} channels). "
                        "Run /unlockdown when it is over."
                    )
        recent = ", ".join(f"<@{i}>" for i in raiders[-20:])
        await self.alert(
            "Raid detected",
            [
                ("Joins", Trusted(f"{len(raiders)} in {window} s (limit {count})"), True),
                ("Action", status, False),
                ("Recent joins", Trusted(truncate(recent, 1000)), False),
            ],
        )

    # --- anti-nuke and alerts ------------------------------------------------------------

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) -> None:
        guild = entry.guild
        if not self.active(guild):
            return
        actor_id = entry.user_id
        alert = security_alert(entry, guild.get_role)
        if alert is not None:
            await self.alert(
                alert.title,
                [
                    ("By", Trusted(f"<@{actor_id}> ({actor_id})"), True),
                    ("Details", Trusted(alert.detail), False),
                ],
                colour=Colour.WARNING,
            )
        if entry.action in DESTRUCTIVE_ACTIONS and actor_id is not None:
            await self.track_destructive(guild, actor_id, DESTRUCTIVE_ACTIONS[entry.action])

    @commands.Cog.listener()
    async def on_staff_destructive_action(
        self, guild: discord.Guild, actor: discord.Member, label: str
    ) -> None:
        """Kicks and bans staff run through the bot, dispatched by the moderation service."""
        if self.active(guild):
            await self.track_destructive(guild, actor.id, label)

    async def track_destructive(self, guild: discord.Guild, actor_id: int, label: str) -> None:
        if is_trusted(
            actor_id,
            owner_id=guild.owner_id,
            bot_id=guild.me.id,
            trusted_ids=self.options.trusted_ids,
        ):
            return
        limit = self.options.nuke_action_limit
        window = self.options.nuke_window_seconds
        if not self.nuke.record(actor_id, limit=limit, window=window):
            return
        outcome = await self.strip_roles(guild, actor_id)
        await self.alert(
            "Anti-nuke: destructive actions over the limit",
            [
                ("Who", Trusted(f"<@{actor_id}> ({actor_id})"), True),
                ("Limit", Trusted(f"{limit} per {window} s; last: {label}"), True),
                ("Action", outcome, False),
            ],
        )

    async def strip_roles(self, guild: discord.Guild, user_id: int) -> str:
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.HTTPException:
                return "Could not find the member; no roles removed."
        roles = removable_roles(member, guild.me)
        kept = [r for r in member.roles if not r.is_default() and r not in roles]
        if roles:
            try:
                await member.remove_roles(*roles, reason="Anti-nuke: too many destructive actions")
            except discord.HTTPException as exc:
                return f"Removing roles failed (HTTP {exc.status}). Act manually now."
        text = f"Removed {len(roles)} roles."
        if kept:
            text += (
                f" {len(kept)} roles could not be removed (managed or above the bot's role)"
                f"{'; kick the bot' if member.bot else ''}: act manually."
            )
        return text

    # --- backups -------------------------------------------------------------------------

    async def take_backup(self, guild: discord.Guild) -> bk.Backup:
        snapshot = bk.snapshot_guild(guild, self.now())
        directory = self.options.backup_dir
        path = await asyncio.to_thread(bk.save_backup, snapshot, directory)
        await asyncio.to_thread(bk.prune_backups, directory, self.options.backup_keep)
        log.info("Saved server backup %s", path.name)
        return snapshot

    async def report_hidden_channels(self, snapshot: bk.Backup) -> None:
        """Tell the board which channels the backup left out, so it can let the bot see
        them. Repeated every day, so it does not ping."""
        hidden = snapshot.hidden_channels
        if not hidden:
            return
        await self.alert(
            "Backup skipped hidden channels",
            [
                ("Skipped", Trusted(f"{len(hidden)} channels the bot cannot see"), True),
                ("Channel IDs", Trusted(truncate(", ".join(map(str, hidden)), 1000)), False),
                (
                    "Fix",
                    "Give the bot's role View Channel on these channels to back them up.",
                    False,
                ),
            ],
            colour=Colour.WARNING,
            ping=False,
        )

    @tasks.loop(time=dt.time(hour=3, tzinfo=dt.UTC))
    async def backup_task(self) -> None:
        guild = self.bot.get_guild(self.bot.home_guild_id)
        if not self.active(guild):
            return
        try:
            snapshot = await self.take_backup(guild)
        except Exception as exc:
            await report_error(self.bot, exc, "antiraid backup task")
            return
        await self.report_hidden_channels(snapshot)

    @backup_task.before_loop
    async def before_backup(self) -> None:
        await self.bot.wait_until_ready()

    @staticmethod
    def require_owner(interaction: discord.Interaction) -> discord.Guild:
        guild = interaction.guild
        if guild is None or guild.owner_id != interaction.user.id:
            raise UserFacingError("Only the server owner can restore a backup.")
        return guild

    @backup_group.command(name="create", description="Back up channels, roles and permissions now")
    @require_staff(StaffLevel.ADMIN)
    # Only backup_keep files are kept: more manual backups would push out the daily ones.
    @user_cooldown(2, 3600)
    async def backup_create(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            raise UserFacingError("This can only be used on the server.")
        snapshot = await self.take_backup(interaction.guild)
        body = f"`{bk.backup_name(snapshot.created_at)}`"
        if snapshot.hidden_channels:
            body += f"\n{len(snapshot.hidden_channels)} channels the bot cannot see were skipped."
        await interaction.response.send_message(
            embed=success_embed("Backup saved", Trusted(body)), ephemeral=True
        )

    @backup_group.command(name="list", description="List saved backups")
    @require_staff(StaffLevel.ADMIN)
    async def backup_list(self, interaction: discord.Interaction) -> None:
        names = await asyncio.to_thread(bk.list_backups, self.options.backup_dir)
        body = bullet_list([Trusted(f"`{n}`") for n in names[:25]]) if names else "No backups yet."
        await interaction.response.send_message(embed=info_embed("Backups", body), ephemeral=True)

    async def backup_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        names = await asyncio.to_thread(bk.list_backups, self.options.backup_dir)
        return [app_commands.Choice(name=n, value=n) for n in names if current in n][:25]

    async def load_plan(self, guild: discord.Guild, name: str) -> bk.RestorePlan:
        try:
            backup = await asyncio.to_thread(bk.load_backup, self.options.backup_dir, name)
        except bk.BackupError as exc:
            raise UserFacingError(str(exc)) from exc
        if backup.guild_id != guild.id:
            raise UserFacingError("That backup belongs to another server.")
        return bk.plan_restore(backup, bk.snapshot_guild(guild, self.now()))

    @backup_group.command(name="restore", description="Restore a backup (server owner only)")
    @app_commands.describe(name="Backup file")
    @app_commands.autocomplete(name=backup_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def backup_restore(
        self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 100]
    ) -> None:
        guild = self.require_owner(interaction)
        plan = await self.load_plan(guild, name)
        if plan.empty:
            await interaction.response.send_message(
                embed=info_embed("Nothing to restore", "The server matches this backup."),
                ephemeral=True,
            )
            return
        lines = plan.lines()
        shown = lines[:PREVIEW_LINES]
        if len(lines) > PREVIEW_LINES:
            shown.append(f"... and {len(lines) - PREVIEW_LINES} more")
        fields: list[Field] = []
        if plan.extra_roles or plan.extra_channels:
            fields.append(
                (
                    "Not touched",
                    f"{len(plan.extra_roles)} roles and {len(plan.extra_channels)} channels "
                    "created after the backup",
                    False,
                )
            )
        if plan.skipped:
            fields.append(("Cannot be restored", truncate("; ".join(plan.skipped), 1000), False))
        embed = warning_embed(
            f"Restore {name}?",
            Trusted("\n".join(f"- {line}" for line in shown)),
            fields=fields,
        )
        await interaction.response.send_message(
            embed=embed, view=RestoreView(self, interaction.user.id, name), ephemeral=True
        )

    async def run_restore(self, interaction: discord.Interaction, name: str) -> None:
        guild = self.require_owner(interaction)
        if self._restore_lock.locked():
            raise UserFacingError("A restore is already running.")
        async with self._restore_lock:
            # Plan again: the server may have changed since the preview.
            plan = await self.load_plan(guild, name)
            report = await bk.apply_restore(guild, plan, f"Backup restore {name}")
        fields: list[Field] = [
            ("Done", Trusted(str(len(report.done))), True),
            ("Failed", Trusted(str(len(report.failed))), True),
        ]
        if report.failed:
            fields.append(("Failures", truncate("; ".join(report.failed), 1000), False))
        if report.reduced:
            fields.append(
                (
                    "Permissions the bot lacks were left out",
                    truncate(", ".join(report.reduced), 1000),
                    False,
                )
            )
        await interaction.followup.send(
            embed=make_embed(
                "Restore finished",
                colour=Colour.SUCCESS if not report.failed else Colour.WARNING,
                fields=fields,
            ),
            ephemeral=True,
        )
        await self.alert(
            "Backup restored",
            [
                ("By", Trusted(f"<@{interaction.user.id}>"), True),
                ("Backup", name, True),
                ("Changes", Trusted(f"{len(report.done)} done, {len(report.failed)} failed"), True),
            ],
            colour=Colour.WARNING,
        )
