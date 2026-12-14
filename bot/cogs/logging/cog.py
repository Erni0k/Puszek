"""Logging and audit: message, member and server logs, stored with a retention period."""

from __future__ import annotations

import asyncio
import io
import logging
from collections import deque
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands, tasks
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot.cogs.logging import formatting as fmt
from bot.cogs.logging.formatting import LogEntry
from bot.cogs.logging.models import LogEvent
from bot.cogs.tickets.logic import is_ticket_place
from bot.core.errors import report_error

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

# Audit log entries can appear a moment after the gateway event.
AUDIT_LOG_DELAY = 1.5
AUDIT_LOG_LIMIT = 20
PURGE_INTERVAL_HOURS = 6


async def purge_expired(
    session_factory: async_sessionmaker, *, days: int, now: datetime | None = None
) -> int:
    """Delete stored events older than ``days``. Returns the number deleted."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    async with session_factory() as session, session.begin():
        result = await session.execute(delete(LogEvent).where(LogEvent.created_at < cutoff))
    return result.rowcount or 0


async def store_entry(
    session_factory: async_sessionmaker,
    entry: LogEntry,
    guild_id: int,
    *,
    now: datetime | None = None,
) -> None:
    async with session_factory() as session, session.begin():
        session.add(
            LogEvent(
                kind=entry.kind,
                log_channel=entry.channel.value,
                guild_id=guild_id,
                channel_id=entry.channel_id,
                subject_id=entry.subject_id,
                actor_id=entry.actor_id,
                content=entry.to_text(),
                created_at=now or datetime.now(UTC),
            )
        )


class Logging(commands.Cog):
    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot
        # Audit log entries already used for webhook logs, so one is not logged twice.
        self._seen_audit_ids: deque[int] = deque(maxlen=200)

    async def cog_load(self) -> None:
        self.purge_task.start()

    async def cog_unload(self) -> None:
        self.purge_task.cancel()

    # --- helpers -------------------------------------------------------------------------

    @property
    def options(self) -> Any:
        return self.bot.config.logging

    def active(self, guild: discord.Guild | None) -> bool:
        """Module enabled and the event comes from the home guild."""
        if guild is None or guild.id != self.bot.home_guild_id:
            return False
        return self.bot.modules.is_enabled_for(self)

    def ignored_channel(self, channel: Any) -> bool:
        """Channels from the config, and ticket places: only the board may read those."""
        return fmt.is_ignored_channel(channel, self.options.ignored_channels) or is_ticket_place(
            channel, self.bot.config.tickets
        )

    def ignored_message(self, message: discord.Message) -> bool:
        return self.ignored_member(message.author) or self.ignored_channel(message.channel)

    def ignored_member(self, member: discord.abc.User) -> bool:
        return self.options.ignore_bots and member.bot

    async def emit(self, entry: LogEntry, guild_id: int) -> None:
        """Post ``entry`` to its log channel and store it."""
        file = None
        if entry.attachment is not None:
            filename, text = entry.attachment
            file = discord.File(io.BytesIO(text.encode("utf-8")), filename=filename)
        await self.bot.modlog.send(
            entry.channel,
            title=entry.title,
            description=entry.description,
            fields=entry.fields,
            colour=entry.colour,
            user=entry.user,
            file=file,
        )
        await store_entry(self.bot.db, entry, guild_id)

    async def find_audit_entry(
        self,
        guild: discord.Guild,
        actions: Iterable[discord.AuditLogAction],
        *,
        target_id: int | None = None,
        channel_id: int | None = None,
    ) -> discord.AuditLogEntry | None:
        if not guild.me.guild_permissions.view_audit_log:
            return None
        await asyncio.sleep(AUDIT_LOG_DELAY)
        try:
            entries = [entry async for entry in guild.audit_logs(limit=AUDIT_LOG_LIMIT)]
        except discord.HTTPException as exc:
            log.warning("Could not read the audit log: HTTP %s", exc.status)
            return None
        return fmt.match_audit_entry(
            entries,
            actions,
            discord.utils.utcnow(),
            target_id=target_id,
            channel_id=channel_id,
            skip_ids=self._seen_audit_ids,
        )

    async def emit_with_actor(
        self,
        entry: LogEntry,
        guild: discord.Guild,
        actions: Iterable[discord.AuditLogAction],
        target_id: int,
    ) -> None:
        audit = await self.find_audit_entry(guild, actions, target_id=target_id)
        await self.emit(fmt.with_actor(entry, audit.user if audit else None), guild.id)

    # --- retention -----------------------------------------------------------------------

    @tasks.loop(hours=PURGE_INTERVAL_HOURS)
    async def purge_task(self) -> None:
        try:
            deleted = await purge_expired(self.bot.db, days=self.options.retention_days)
        except Exception as exc:
            # Report and keep the loop running; an exception would stop it for good.
            await report_error(self.bot, exc, "logging retention task")
            return
        if deleted:
            log.info("Deleted %d log events past retention", deleted)

    @purge_task.before_loop
    async def before_purge(self) -> None:
        await self.bot.wait_until_ready()

    # --- message log ---------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if not self.active(after.guild) or self.ignored_message(after):
            return
        entry = fmt.message_edit_entry(before, after)
        if entry is not None:
            await self.emit(entry, after.guild.id)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if not self.active(message.guild) or self.ignored_message(message):
            return
        await self.emit(fmt.message_delete_entry(message), message.guild.id)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        if not self.active(guild):
            return
        channel = guild.get_channel_or_thread(payload.channel_id) or discord.Object(
            payload.channel_id
        )
        if self.ignored_channel(channel):
            return
        messages = [m for m in payload.cached_messages if not self.ignored_message(m)]
        entry = fmt.bulk_delete_entry(
            channel, messages, len(payload.message_ids), discord.utils.utcnow()
        )
        await self.emit(entry, guild.id)

    # --- member log ----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not self.active(member.guild):
            return
        if member.bot:
            # Bot additions are a server change and always logged.
            await self.emit_with_actor(
                fmt.bot_added_entry(member),
                member.guild,
                [discord.AuditLogAction.bot_add],
                member.id,
            )
        if self.ignored_member(member):
            return
        await self.emit(fmt.member_join_entry(member, discord.utils.utcnow()), member.guild.id)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if not self.active(member.guild) or self.ignored_member(member):
            return
        await self.emit(fmt.member_leave_entry(member, discord.utils.utcnow()), member.guild.id)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if not self.active(after.guild) or self.ignored_member(after):
            return
        for entry, action in fmt.member_update_entries(before, after, discord.utils.utcnow()):
            await self.emit_with_actor(entry, after.guild, [action], after.id)

    # --- server log ----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        if not self.active(channel.guild):
            return
        await self.emit_with_actor(
            fmt.channel_create_entry(channel),
            channel.guild,
            [discord.AuditLogAction.channel_create],
            channel.id,
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        if not self.active(channel.guild):
            return
        await self.emit_with_actor(
            fmt.channel_delete_entry(channel),
            channel.guild,
            [discord.AuditLogAction.channel_delete],
            channel.id,
        )

    @commands.Cog.listener()
    async def on_guild_channel_update(
        self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel
    ) -> None:
        if not self.active(after.guild):
            return
        result = fmt.channel_update_entry(before, after)
        if result is not None:
            entry, actions = result
            await self.emit_with_actor(entry, after.guild, actions, after.id)

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        if not self.active(role.guild):
            return
        await self.emit_with_actor(
            fmt.role_create_entry(role), role.guild, [discord.AuditLogAction.role_create], role.id
        )

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        if not self.active(role.guild):
            return
        await self.emit_with_actor(
            fmt.role_delete_entry(role), role.guild, [discord.AuditLogAction.role_delete], role.id
        )

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        if not self.active(after.guild):
            return
        entry = fmt.role_update_entry(before, after)
        if entry is not None:
            await self.emit_with_actor(
                entry, after.guild, [discord.AuditLogAction.role_update], after.id
            )

    @commands.Cog.listener()
    async def on_webhooks_update(self, channel: discord.abc.GuildChannel) -> None:
        if not self.active(channel.guild):
            return
        audit = await self.find_audit_entry(
            channel.guild, [discord.AuditLogAction.webhook_create], channel_id=channel.id
        )
        if audit is None:
            await self.emit(fmt.webhooks_changed_entry(channel), channel.guild.id)
            return
        self._seen_audit_ids.append(audit.id)
        name = getattr(audit.after, "name", None)
        entry = fmt.with_actor(fmt.webhook_create_entry(channel, name), audit.user)
        await self.emit(entry, channel.guild.id)

    @commands.Cog.listener()
    async def on_integration_create(self, integration: discord.Integration) -> None:
        if not self.active(integration.guild):
            return
        await self.emit(fmt.integration_create_entry(integration), integration.guild.id)

    @commands.Cog.listener()
    async def on_raw_integration_delete(self, payload: discord.RawIntegrationDeleteEvent) -> None:
        guild = self.bot.get_guild(payload.guild_id)
        if not self.active(guild):
            return
        entry = fmt.integration_delete_entry(payload.integration_id, payload.application_id)
        await self.emit(entry, guild.id)
