"""Automod: spam, phishing links, invites, compromised accounts, dangerous attachments
and pasted secrets, plus sync of Discord's built-in AutoMod rules (replaces the MEE6 and
Carl-bot automod). Discord's own AutoMod stays the first layer.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import delete, insert, select

from bot.cogs.automod import detectors as det
from bot.cogs.automod.models import PhishingDomain
from bot.cogs.automod.native import SyncResult, desired_rules, sync_rules
from bot.cogs.moderation import get_moderation
from bot.cogs.tickets.logic import is_ticket_place
from bot.core.cooldowns import CooldownBucket
from bot.core.errors import UserFacingError, report_error
from bot.core.http import HttpError
from bot.core.modlog import LogChannel
from bot.core.permissions import StaffLevel, require_staff, staff_level
from bot.utils.embeds import Colour, Field, Trusted, info_embed, success_embed, truncate
from bot.utils.secrets import KIND_LABELS, secret_kinds

if TYPE_CHECKING:
    from bot.config import AutomodConfig
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

# Invite lookups are cached: resolved for an hour, unknown codes for 10 minutes.
INVITE_CACHE_SECONDS = 3600
INVITE_MISS_SECONDS = 600
# One burst is punished once; later messages of the burst are only deleted.
PUNISH_COOLDOWN_SECONDS = 30
# Emoji and caps strikes count within this window.
STRIKE_WINDOW_SECONDS = 600
# Members over this many automod deletions within STRIKE_WINDOW_SECONDS are timed out even
# if the rule itself only deletes (invites, attachments, secrets).
MAX_DELETIONS = 5
INVITE_CACHE_SIZE = 2000
PHISHING_MAX_BYTES = 5_000_000
EXCERPT_LIMIT = 300


@dataclass(frozen=True, slots=True)
class Violation:
    rule: str
    detail: str
    # Timeout in minutes, or None for delete only.
    timeout_minutes: int | None = None
    # Other messages of the burst to delete, as (channel ID, message ID).
    burst: tuple[tuple[int, int], ...] = ()
    # Text for a DM to the author, if any.
    dm: str | None = None
    # Whether the message content may appear in the mod log.
    show_content: bool = True


def channel_scope_ids(channel: Any) -> set[int]:
    """The channel, its parent (for threads) and its category."""
    ids = {channel.id}
    parent = getattr(channel, "parent", None)
    if getattr(channel, "parent_id", None):
        ids.add(channel.parent_id)
    for source in (channel, parent):
        category_id = getattr(source, "category_id", None) if source is not None else None
        if category_id:
            ids.add(category_id)
    return ids


def in_channels(channel: Any, configured: Iterable[int]) -> bool:
    return bool(channel_scope_ids(channel).intersection(configured))


def message_text(message: discord.Message) -> str:
    """Everything a member can write into a message: the content, forwarded messages and
    poll texts."""
    parts = [message.content or ""]
    parts += [snapshot.content for snapshot in getattr(message, "message_snapshots", ())]
    if poll := getattr(message, "poll", None):
        parts += [str(poll.question), *(answer.text for answer in poll.answers)]
    return "\n".join(part for part in parts if part)


def message_attachments(message: discord.Message) -> list[discord.Attachment]:
    """The attachments of a message, including forwarded ones."""
    snapshots = getattr(message, "message_snapshots", ())
    return [*message.attachments, *(a for s in snapshots for a in s.attachments)]


def secret_dm(kinds: list[str], channel_name: str) -> str:
    labels = ", ".join(KIND_LABELS.get(kind, kind) for kind in kinds)
    return (
        f"Your message in #{channel_name} was deleted because it looked like it contained "
        f"{labels}. The content was not logged, but anyone could have seen it before it "
        "was removed: treat it as leaked and revoke or rotate it now (reset the token or "
        "key, change the password)."
    )


class Automod(commands.Cog):
    automod_group = app_commands.Group(
        name="automod",
        description="Automod",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot: PuszekBot, clock: det.Clock = time.monotonic) -> None:
        self.bot = bot
        self.clock = clock
        self.tracker = det.SpamTracker(clock)
        self.punished = det.RecentActions(PUNISH_COOLDOWN_SECONDS, clock)
        self.deletions = CooldownBucket(MAX_DELETIONS, STRIKE_WINDOW_SECONDS, clock)
        self.strikes: dict[int, list[float]] = defaultdict(list)
        self.phishing: frozenset[str] = frozenset()
        self.phishing_refreshed: float | None = None
        self.invite_cache: dict[str, tuple[int | None, float]] = {}
        self._synced_once = False
        self._refresh_lock = asyncio.Lock()

    @property
    def options(self) -> AutomodConfig:
        return self.bot.config.automod

    async def cog_load(self) -> None:
        self.phishing_task.change_interval(hours=self.options.phishing_refresh_hours)
        self.phishing_task.start()

    async def cog_unload(self) -> None:
        self.phishing_task.cancel()

    # --- phishing list -------------------------------------------------------------------

    async def load_phishing(self) -> None:
        async with self.bot.db() as session:
            rows = (await session.scalars(select(PhishingDomain.domain))).all()
        self.phishing = frozenset(rows)

    async def store_phishing(self, domains: set[str]) -> None:
        async with self.bot.db() as session, session.begin():
            await session.execute(delete(PhishingDomain))
            if domains:
                await session.execute(
                    insert(PhishingDomain), [{"domain": d} for d in sorted(domains)]
                )
        self.phishing = frozenset(domains)
        self.phishing_refreshed = self.clock()

    async def refresh_phishing(self) -> int:
        """Fetch the public list and replace the stored domains. Returns the count.

        Raises :class:`UserFacingError` when the list is not configured or cannot be
        fetched; the previous list stays in use.
        """
        url = self.options.phishing_list_url
        if not url:
            raise UserFacingError("No phishing list is configured (automod.phishing_list_url).")
        async with self._refresh_lock:
            try:
                response = await self.bot.web.get(url, max_bytes=PHISHING_MAX_BYTES)
            except (HttpError, TimeoutError, aiohttp.ClientError) as exc:
                log.warning("Could not fetch the phishing list: %s", type(exc).__name__)
                raise UserFacingError(
                    f"Could not fetch the phishing list ({type(exc).__name__})."
                ) from exc
            if not response.ok:
                raise UserFacingError(f"The phishing list returned HTTP {response.status}.")
            domains = det.parse_domain_list(response.text())
            if not domains:
                raise UserFacingError("The phishing list was empty or invalid; kept the old one.")
            await self.store_phishing(domains)
        log.info("Loaded %d phishing domains", len(domains))
        return len(domains)

    @tasks.loop(hours=6)
    async def phishing_task(self) -> None:
        if not self.bot.modules.is_enabled_for(self) or not self.options.phishing_list_url:
            return
        try:
            await self.refresh_phishing()
        except UserFacingError:
            return  # already logged; the stored list stays in use
        except Exception as exc:
            await report_error(self.bot, exc, "automod phishing list task")

    @phishing_task.before_loop
    async def before_phishing(self) -> None:
        await self.bot.wait_until_ready()
        # The stored list protects until (and if) the first refresh succeeds.
        try:
            await self.load_phishing()
        except Exception as exc:
            await report_error(self.bot, exc, "automod phishing list load")

    # --- Discord AutoMod -----------------------------------------------------------------

    async def sync_native(self, guild: discord.Guild) -> SyncResult:
        if not guild.me.guild_permissions.manage_guild:
            raise UserFacingError("The bot needs the Manage Server permission to sync AutoMod.")
        roles = self.bot.config.roles
        mention_limit = int(self.bot.settings_store.get("thresholds.max_mentions_per_message"))
        specs = desired_rules(self.options.native, mention_limit)
        return await sync_rules(
            guild,
            guild.me.id,
            specs,
            exempt_roles=[*roles.board, *roles.moderators],
            exempt_channels=list(self.options.exempt_channels),
            alert_channel_id=self.bot.settings_store.get("channels.mod_log"),
        )

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self._synced_once or not self.bot.modules.is_enabled_for(self):
            return
        self._synced_once = True
        if not self.options.native.enabled:
            return
        guild = self.bot.get_guild(self.bot.home_guild_id)
        if guild is None:
            return
        try:
            result = await self.sync_native(guild)
        except UserFacingError as exc:
            log.warning("AutoMod sync skipped: %s", exc)
            return
        except discord.HTTPException as exc:
            log.warning("AutoMod sync failed: HTTP %s", exc.status)
            return
        if result.failed:
            log.warning("AutoMod sync: %d rules failed", len(result.failed))

    # --- checks --------------------------------------------------------------------------

    def is_exempt(self, message: discord.Message) -> bool:
        guild = message.guild
        author = message.author
        if guild is None or guild.id != self.bot.home_guild_id:
            return True
        if author.bot or message.webhook_id is not None or not isinstance(author, discord.Member):
            return True
        if staff_level(author, self.bot.config.roles) >= StaffLevel.MODERATOR:
            return True
        return in_channels(message.channel, self.options.exempt_channels)

    def check_secrets(self, message: discord.Message) -> Violation | None:
        if not self.options.detect_secrets:
            return None
        kinds = secret_kinds(message_text(message))
        if not kinds:
            return None
        name = getattr(message.channel, "name", "a channel")
        return Violation(
            "Secret in message",
            ", ".join(kinds),
            dm=secret_dm(kinds, name),
            show_content=False,
        )

    def check_attachments(self, message: discord.Message) -> Violation | None:
        blocked = [
            a.filename
            for a in message_attachments(message)
            if det.blocked_attachment(a.filename, self.options.blocked_extensions)
        ]
        if not blocked or in_channels(message.channel, self.options.attachment_channels):
            return None
        return Violation(
            "Dangerous attachment",
            ", ".join(blocked),
            dm=(
                "Your message was deleted because it had an attachment type that is not "
                f"allowed here ({', '.join(blocked)[:200]}). Share code as text or a link "
                "to a repository instead."
            ),
        )

    def phishing_domains(self, text: str) -> list[str]:
        blocklist = self.phishing | set(self.options.blocked_domains)
        return det.blocked_domains(text, blocklist, self.options.allowed_domains)

    def check_phishing(self, message: discord.Message) -> Violation | None:
        found = self.phishing_domains(message_text(message))
        if not found:
            return None
        return Violation(
            "Phishing link",
            ", ".join(found),
            timeout_minutes=self.options.phishing_timeout_minutes,
        )

    async def resolve_invite(self, code: str) -> tuple[bool, int | None]:
        """``(known, guild_id)``: ``known`` is false on transient errors (fail open)."""
        now = self.clock()
        cached = self.invite_cache.get(code)
        if cached is not None:
            guild_id, expires = cached
            if now < expires:
                return True, guild_id
        try:
            invite = await self.bot.fetch_invite(code, with_counts=False)
        except discord.NotFound:
            self.cache_invite(code, None, now + INVITE_MISS_SECONDS)
            return True, None
        except discord.HTTPException as exc:
            log.warning("Could not resolve an invite: HTTP %s", exc.status)
            return False, None
        guild_id = invite.guild.id if invite.guild is not None else None
        self.cache_invite(code, guild_id, now + INVITE_CACHE_SECONDS)
        return True, guild_id

    def cache_invite(self, code: str, guild_id: int | None, expires: float) -> None:
        if len(self.invite_cache) >= INVITE_CACHE_SIZE:
            self.invite_cache.clear()
        self.invite_cache[code] = (guild_id, expires)

    async def foreign_invite(self, text: str) -> str | None:
        """The first invite code in ``text`` that is not allowed here."""
        if not self.options.block_invites:
            return None
        for code in det.extract_invites(text):
            if code in self.options.allowed_invite_codes:
                continue
            known, guild_id = await self.resolve_invite(code)
            if not known:
                continue
            if not det.invite_allowed(
                code,
                guild_id,
                home_guild_id=self.bot.home_guild_id,
                allowed_guilds=self.options.allowed_invite_guilds,
                allowed_codes=self.options.allowed_invite_codes,
            ):
                return code
        return None

    async def check_invites(self, message: discord.Message) -> Violation | None:
        code = await self.foreign_invite(message_text(message))
        if code is None:
            return None
        return Violation(
            "Invite to another server",
            f"discord.gg/{code}",
            dm="Your message was deleted: invites to other servers are not allowed here.",
        )

    async def ensure_postable(self, text: str) -> None:
        """Raise :class:`UserFacingError` if the bot must not repost ``text`` for a member.
        The bot's own messages are exempt from automod, so modules check before posting."""
        if self.options.detect_secrets and secret_kinds(text):
            raise UserFacingError("This looks like it contains a password, token or key.")
        if self.phishing_domains(text):
            raise UserFacingError("This contains a link to a blocked site.")
        if await self.foreign_invite(text):
            raise UserFacingError("Invites to other servers are not allowed here.")

    def check_bursts(self, message: discord.Message) -> Violation | None:
        """Rate, duplicate and cross-channel checks; needs the message tracked first."""
        user = message.author.id
        opts = self.options
        if det.has_link(message_text(message)):
            verdict = self.tracker.check_cross_channel(
                user,
                channels=opts.compromised_channel_count,
                window=opts.compromised_window_seconds,
            )
            if verdict:
                return Violation(
                    "Compromised account",
                    verdict.reason,
                    timeout_minutes=opts.compromised_timeout_minutes,
                    burst=tuple(verdict.messages),
                )
        settings = self.bot.settings_store
        verdict = self.tracker.check_rate(
            user,
            limit=int(settings.get("thresholds.spam_message_count")),
            window=int(settings.get("thresholds.spam_window_seconds")),
        ) or self.tracker.check_duplicates(
            user, count=opts.duplicate_count, window=opts.duplicate_window_seconds
        )
        if verdict:
            return Violation(
                "Spam",
                verdict.reason,
                timeout_minutes=opts.spam_timeout_minutes,
                burst=tuple(verdict.messages),
            )
        return None

    def add_strike(self, user_id: int) -> int:
        now = self.clock()
        strikes = [t for t in self.strikes[user_id] if now - t < STRIKE_WINDOW_SECONDS]
        strikes.append(now)
        self.strikes[user_id] = strikes
        if len(self.strikes) > 5000:
            self.strikes = defaultdict(
                list, {k: v for k, v in self.strikes.items() if v and now - v[-1] < 600}
            )
        return len(strikes)

    def check_formatting(self, message: discord.Message) -> Violation | None:
        opts = self.options
        text = message_text(message)
        emoji = det.count_emoji(text)
        if emoji > opts.max_emoji:
            detail = f"{emoji} emoji"
        elif det.is_caps_spam(text, min_letters=opts.caps_min_letters, percent=opts.caps_percent):
            detail = "too many capital letters"
        else:
            return None
        strikes = self.add_strike(message.author.id)
        timeout = opts.spam_timeout_minutes if strikes >= opts.strikes_before_timeout else None
        return Violation(
            "Emoji or caps spam",
            f"{detail} (strike {strikes})",
            timeout_minutes=timeout,
            dm=None if timeout else f"Your message was deleted: {detail}.",
        )

    async def evaluate(self, message: discord.Message, *, edited: bool = False) -> Violation | None:
        """Run every check in order of severity; the first hit wins."""
        if violation := self.check_secrets(message):
            return violation
        if not edited and (violation := self.check_attachments(message)):
            return violation
        if violation := self.check_phishing(message):
            return violation
        if violation := await self.check_invites(message):
            return violation
        if not edited:
            self.tracker.add(
                message.author.id, message.id, message.channel.id, message_text(message)
            )
            if violation := self.check_bursts(message):
                return violation
        return self.check_formatting(message)

    # --- actions -------------------------------------------------------------------------

    async def delete_messages(
        self, message: discord.Message, burst: Iterable[tuple[int, int]]
    ) -> None:
        by_channel: dict[int, set[int]] = defaultdict(set)
        by_channel[message.channel.id].add(message.id)
        for channel_id, message_id in burst:
            by_channel[channel_id].add(message_id)
        guild = message.guild
        if guild is None:
            return
        for channel_id, ids in by_channel.items():
            channel = guild.get_channel_or_thread(channel_id)
            if not isinstance(channel, discord.TextChannel | discord.Thread | discord.VoiceChannel):
                continue
            try:
                await channel.delete_messages([discord.Object(i) for i in ids], reason="Automod")
            except discord.NotFound:
                continue  # already deleted
            except discord.HTTPException as exc:
                log.warning("Automod could not delete messages: HTTP %s", exc.status)
        self.tracker.forget(message.author.id)

    async def timeout(self, member: discord.Member, violation: Violation) -> str:
        """Time the member out through the moderation module. Returns a status line."""
        service = get_moderation(self.bot)
        if service is None:
            return "No timeout: the moderation module is disabled."
        if not self.punished.check_and_mark(member.id):
            return "Already punished for this burst."
        minutes = violation.timeout_minutes or 0
        reason = f"Automod: {violation.rule.lower()} ({violation.detail})"
        try:
            result = await service.timeout(
                member.guild,
                member.guild.me,
                member,
                timedelta(minutes=minutes),
                truncate(reason, 500),
                automatic=True,
            )
        except UserFacingError as exc:
            return f"No timeout: {exc}"
        except discord.HTTPException as exc:
            return f"No timeout: Discord refused it (HTTP {exc.status})."
        return f"Timed out for {minutes} min (case #{result.case.id})."

    async def act(self, message: discord.Message, violation: Violation) -> None:
        member = message.author
        if not isinstance(member, discord.Member):
            return
        await self.delete_messages(message, violation.burst)
        outcome = "Message deleted."
        if violation.timeout_minutes:
            outcome = await self.timeout(member, violation)
        if violation.dm:
            try:
                await member.send(violation.dm)
            except discord.HTTPException:
                log.debug("Could not DM %s about an automod action", member.id)
        fields: list[Field] = [
            ("Member", Trusted(f"{member.mention} ({member.id})"), True),
            ("Channel", Trusted(f"<#{message.channel.id}>"), True),
            ("Detail", violation.detail, False),
            ("Action", outcome, False),
        ]
        private = is_ticket_place(message.channel, self.bot.config.tickets)
        text = message_text(message)
        if violation.show_content and text and not private:
            fields.append(("Message", truncate(text, EXCERPT_LIMIT), False))
        await self.bot.modlog.send(
            LogChannel.MOD,
            title=f"Automod: {violation.rule}",
            colour=Colour.WARNING,
            fields=fields,
            user=member,
        )

    async def handle(self, message: discord.Message, *, edited: bool = False) -> None:
        if not self.bot.modules.is_enabled_for(self) or self.is_exempt(message):
            return
        violation = await self.evaluate(message, edited=edited)
        if violation is None:
            return
        if violation.timeout_minutes is None and self.deletions.hit(message.author.id):
            violation = replace(
                violation,
                detail=f"{violation.detail} (more than {MAX_DELETIONS} deletions in a row)",
                timeout_minutes=self.options.spam_timeout_minutes,
            )
        await self.act(message, violation)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        await self.handle(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if before.content == after.content:
            return
        await self.handle(after, edited=True)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        """Edits of messages that are no longer cached, for which ``on_message_edit`` does
        not run: a link could otherwise be edited into an old message."""
        if payload.cached_message is None and payload.message.edited_at is not None:
            await self.handle(payload.message, edited=True)

    # --- commands ------------------------------------------------------------------------

    @automod_group.command(name="status", description="Show automod settings and state")
    @require_staff(StaffLevel.MODERATOR)
    async def status(self, interaction: discord.Interaction) -> None:
        opts = self.options
        settings = self.bot.settings_store
        refreshed = (
            "never (since start)"
            if self.phishing_refreshed is None
            else f"{int((self.clock() - self.phishing_refreshed) // 60)} min ago"
        )
        lines = [
            f"Rate limit: {settings.get('thresholds.spam_message_count')} messages per "
            f"{settings.get('thresholds.spam_window_seconds')} s",
            f"Duplicates: {opts.duplicate_count} in {opts.duplicate_window_seconds} s",
            f"Emoji: max {opts.max_emoji}; caps: {opts.caps_percent}% of "
            f"{opts.caps_min_letters}+ letters",
            f"Compromised accounts: {opts.compromised_channel_count} channels in "
            f"{opts.compromised_window_seconds} s",
            f"Phishing domains: {len(self.phishing)} (refreshed {refreshed})",
            f"Invites blocked: {'yes' if opts.block_invites else 'no'}",
            f"Secrets detection: {'on' if opts.detect_secrets else 'off'}",
            f"Discord AutoMod sync: {'on' if opts.native.enabled else 'off'}",
        ]
        await interaction.response.send_message(
            embed=info_embed("Automod", Trusted("\n".join(lines))), ephemeral=True
        )

    @automod_group.command(name="sync", description="Sync Discord AutoMod rules with the config")
    @require_staff(StaffLevel.ADMIN)
    async def sync(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            raise UserFacingError("This can only be used on the server.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.sync_native(interaction.guild)
        lines = [
            f"Created: {', '.join(result.created) or '-'}",
            f"Updated: {', '.join(result.updated) or '-'}",
            f"Deleted: {', '.join(result.deleted) or '-'}",
        ]
        if result.failed:
            lines.append(f"Failed: {'; '.join(result.failed)}")
        await interaction.followup.send(
            embed=success_embed("AutoMod synced", "\n".join(lines)), ephemeral=True
        )

    @automod_group.command(name="refresh", description="Fetch the phishing domain list now")
    @require_staff(StaffLevel.ADMIN)
    async def refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        count = await self.refresh_phishing()
        await interaction.followup.send(
            embed=success_embed("Phishing list refreshed", f"{count} domains loaded."),
            ephemeral=True,
        )
