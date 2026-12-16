"""Moderation service: cases, actions, escalation, temporary bans and locks.

Commands in :mod:`bot.cogs.moderation.cog` are thin wrappers around this service.
Other modules (automod, antiraid) use it too; get it with
:func:`bot.cogs.moderation.get_moderation`.
"""

from __future__ import annotations

import asyncio
import enum
import logging
import math
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot.cogs.moderation.models import ModCase, SavedOverwrite, TempBan
from bot.config import MAX_TIMEOUT_MINUTES, EscalationStep, ModerationConfig
from bot.core.errors import UserFacingError
from bot.core.modlog import LogChannel
from bot.core.permissions import ensure_can_act_on
from bot.utils.embeds import Colour, Field, Trusted, escape_user_text, make_embed, truncate
from bot.utils.time import format_duration

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

Clock = Callable[[], datetime]
AnyUser = discord.Member | discord.User

MAX_TIMEOUT = timedelta(minutes=MAX_TIMEOUT_MINUTES)
AUDIT_REASON_LIMIT = 512
REASON_LIMIT = 500
NOTE_LIMIT = 1000
HISTORY_PAGE_SIZE = 10


class Action(enum.StrEnum):
    WARN = "warn"
    TIMEOUT = "timeout"
    UNTIMEOUT = "untimeout"
    KICK = "kick"
    BAN = "ban"
    UNBAN = "unban"
    SOFTBAN = "softban"
    NOTE = "note"


ACTION_LABELS = {
    Action.WARN: "Warning",
    Action.TIMEOUT: "Timeout",
    Action.UNTIMEOUT: "Timeout removed",
    Action.KICK: "Kick",
    Action.BAN: "Ban",
    Action.UNBAN: "Unban",
    Action.SOFTBAN: "Softban",
    Action.NOTE: "Note",
}

# Titles of the confirmation a moderator gets, e.g. "Member kicked".
ACTION_HEADLINES = {
    Action.WARN: "Member warned",
    Action.TIMEOUT: "Member timed out",
    Action.UNTIMEOUT: "Timeout removed",
    Action.KICK: "Member kicked",
    Action.BAN: "User banned",
    Action.UNBAN: "User unbanned",
    Action.SOFTBAN: "Member softbanned",
    Action.NOTE: "Note added",
}

ACTION_ICONS = {
    Action.WARN: "⚠️",
    Action.TIMEOUT: "⏳",
    Action.UNTIMEOUT: "🔓",
    Action.KICK: "👢",
    Action.BAN: "🔨",
    Action.UNBAN: "🔓",
    Action.SOFTBAN: "🧹",
    Action.NOTE: "📝",
}

ACTION_COLOURS = {
    Action.WARN: Colour.WARNING,
    Action.TIMEOUT: discord.Colour.orange(),
    Action.KICK: discord.Colour.orange(),
    Action.SOFTBAN: discord.Colour.orange(),
    Action.BAN: Colour.ERROR,
    Action.UNTIMEOUT: Colour.SUCCESS,
    Action.UNBAN: Colour.SUCCESS,
    Action.NOTE: Colour.INFO,
}

# What the DM says happened, e.g. "You were warned on <server>".
DM_VERBS = {
    Action.WARN: "warned",
    Action.TIMEOUT: "timed out",
    Action.KICK: "kicked",
    Action.SOFTBAN: "kicked (and your recent messages were deleted)",
    Action.BAN: "banned",
}

# Actions reported to the anti-nuke limiter when a staff member runs them through the bot.
DESTRUCTIVE_ACTIONS = {
    Action.KICK: "member kicked with the bot",
    Action.SOFTBAN: "member softbanned with the bot",
    Action.BAN: "member banned with the bot",
}

# Permissions denied to locked roles by /lock and /lockdown.
LOCK_PERMISSIONS = (
    "send_messages",
    "send_messages_in_threads",
    "create_public_threads",
    "create_private_threads",
    "add_reactions",
)


class LockScope(enum.StrEnum):
    SERVER = "server"
    CHANNEL = "channel"


# --- pure helpers ------------------------------------------------------------------------


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; they are stored in UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def escalation_step(warn_count: int, steps: Sequence[EscalationStep]) -> EscalationStep | None:
    """The step for ``warn_count`` warnings: the one with the highest ``warns`` reached.

    With steps at 3 (timeout) and 5 (kick): 1-2 warnings do nothing, 3-4 time out and
    5 or more kick.
    """
    reached = [step for step in steps if step.warns <= warn_count]
    return max(reached, key=lambda step: step.warns, default=None)


def step_duration(step: EscalationStep) -> timedelta | None:
    return timedelta(minutes=step.duration_minutes) if step.duration_minutes else None


def audit_reason(case_id: int, reason: str, actor: discord.abc.User) -> str:
    """Reason for the Discord audit log. Starts with the case number (see is_own_ban)."""
    return truncate(f"Case #{case_id}: {reason} (by {actor})", AUDIT_REASON_LIMIT)


def is_own_ban(ban_reason: str | None, case_id: int) -> bool:
    """Whether a ban still comes from ``case_id``, i.e. nobody replaced it since."""
    return bool(ban_reason) and ban_reason.startswith(f"Case #{case_id}:")


def lock_overwrite(current: discord.PermissionOverwrite) -> discord.PermissionOverwrite:
    """``current`` with the lock permissions denied; everything else unchanged."""
    allow, deny = current.pair()
    locked = discord.PermissionOverwrite.from_pair(allow, deny)
    locked.update(**dict.fromkeys(LOCK_PERMISSIONS, False))
    return locked


def overwrite_from_saved(row: SavedOverwrite) -> discord.PermissionOverwrite | None:
    """The overwrite to restore; ``None`` means the role had none and it is removed."""
    if not row.existed:
        return None
    return discord.PermissionOverwrite.from_pair(
        discord.Permissions(row.allow), discord.Permissions(row.deny)
    )


def missing_lock_permissions(bot_permissions: discord.Permissions) -> list[str]:
    """Guild permissions the bot needs to change channel overwrites for a lock.

    Discord only lets the bot deny permissions it has itself.
    """
    needed = ("manage_roles", "manage_channels", *LOCK_PERMISSIONS)
    return [name for name in needed if not getattr(bot_permissions, name)]


def lock_roles(guild: discord.Guild, member_role_id: int | None) -> list[discord.Role]:
    """Roles a lock applies to: ``@everyone`` and the member role, if configured."""
    roles = [guild.default_role]
    member_role = guild.get_role(member_role_id) if member_role_id else None
    if member_role is not None and member_role != guild.default_role:
        roles.append(member_role)
    return roles


def lockable_channels(guild: discord.Guild) -> list[discord.abc.GuildChannel]:
    """Channels a server lockdown edits. Categories are left alone: editing them does not
    change channels that already exist, and threads follow their parent channel."""
    return [c for c in guild.channels if not isinstance(c, discord.CategoryChannel)]


def mention_with_name(user_id: int, name: str) -> Trusted:
    return Trusted(f"<@{user_id}> ({escape_user_text(name)})")


def timestamp(value: datetime, style: str = "f") -> Trusted:
    return Trusted(f"<t:{int(as_utc(value).timestamp())}:{style}>")


def duration_text(case: ModCase) -> Trusted | None:
    """How long the action lasts, or ``None`` if it has no duration."""
    if case.duration_seconds:
        duration = timedelta(seconds=case.duration_seconds)
        until = as_utc(case.created_at) + duration
        return Trusted(f"{format_duration(duration)} (until {timestamp(until)})")
    return Trusted("Permanent") if case.action == Action.BAN else None


def case_fields(case: ModCase) -> list[Field]:
    """Embed fields describing a case (for the mod log)."""
    moderator = Trusted(f"<@{case.moderator_id}>")
    if case.automatic:
        moderator = Trusted(f"{moderator} (automatic)")
    fields: list[Field] = [
        ("User", mention_with_name(case.user_id, case.user_name), True),
        ("Moderator", moderator, True),
    ]
    duration = duration_text(case)
    if duration is not None:
        fields.append(("Duration", duration, True))
    fields.append(("Reason", case.reason, False))
    if case.dm_sent is not None:
        fields.append(("DM", "Delivered" if case.dm_sent else "Could not be delivered", True))
    if case.edited_at is not None and case.edited_by is not None:
        fields.append(
            (
                "Edited",
                Trusted(f"by <@{case.edited_by}> {timestamp(case.edited_at, 'R')}"),
                True,
            )
        )
    return fields


def case_title(case: ModCase) -> str:
    return f"Case #{case.id} | {ACTION_LABELS.get(Action(case.action), case.action)}"


# --- results -----------------------------------------------------------------------------


@dataclass
class ActionResult:
    case: ModCase
    dm_sent: bool | None = None
    # Set for warnings that triggered an escalation step.
    escalation: ActionResult | None = None
    escalation_error: str | None = None


@dataclass(frozen=True)
class HistoryPage:
    """One page of a user's cases, newest first, with totals over all of them."""

    cases: list[ModCase]
    counts: dict[str, int]
    recent_warns: int
    window_days: int
    number: int
    pages: int


@dataclass
class LockResult:
    changed: list[discord.abc.GuildChannel] = field(default_factory=list)
    failed: list[discord.abc.GuildChannel] = field(default_factory=list)


@dataclass
class UnlockResult:
    restored: int = 0
    failed: int = 0
    # Channels or roles deleted since the lock; nothing to restore there.
    gone: int = 0


def _utcnow() -> datetime:
    return datetime.now(UTC)


# --- service -----------------------------------------------------------------------------


class ModerationService:
    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock
        self._lock_mutex = asyncio.Lock()

    @property
    def db(self) -> async_sessionmaker:
        return self.bot.db

    @property
    def options(self) -> ModerationConfig:
        return self.bot.config.moderation

    # --- cases ---------------------------------------------------------------------------

    async def create_case(
        self,
        *,
        guild_id: int,
        action: Action,
        user: discord.abc.User,
        moderator_id: int,
        reason: str,
        duration: timedelta | None = None,
        automatic: bool = False,
    ) -> ModCase:
        case = ModCase(
            guild_id=guild_id,
            action=action.value,
            user_id=user.id,
            user_name=truncate(str(user), 100),
            moderator_id=moderator_id,
            reason=reason,
            duration_seconds=int(duration.total_seconds()) if duration else None,
            automatic=automatic,
            created_at=self.clock(),
        )
        async with self.db() as session, session.begin():
            session.add(case)
        return case

    async def get_case(self, case_id: int) -> ModCase | None:
        async with self.db() as session:
            return await session.get(ModCase, case_id)

    async def edit_reason(
        self, guild: discord.Guild, actor: discord.Member, case_id: int, reason: str
    ) -> ModCase:
        """Change the reason of a case and log it. Staff must not rewrite cases about
        themselves or their superiors."""
        async with self.db() as session, session.begin():
            case = await session.get(ModCase, case_id)
            if case is None:
                raise UserFacingError(f"Case #{case_id} does not exist.")
            subject = guild.get_member(case.user_id) or discord.Object(id=case.user_id)
            ensure_can_act_on(actor, subject, guild.me)
            old_reason = case.reason
            case.reason = reason
            case.edited_by = actor.id
            case.edited_at = self.clock()
        await self.bot.modlog.send(
            LogChannel.MOD,
            title=f"Case #{case.id} edited",
            fields=[
                ("Editor", Trusted(actor.mention), True),
                ("Old reason", old_reason, False),
                ("New reason", reason, False),
            ],
        )
        return case

    async def _set_dm_sent(self, case: ModCase, value: bool) -> None:
        async with self.db() as session, session.begin():
            row = await session.get(ModCase, case.id)
            if row is not None:
                row.dm_sent = value
        case.dm_sent = value

    async def _delete_case(self, case_id: int) -> None:
        async with self.db() as session, session.begin():
            await session.execute(delete(ModCase).where(ModCase.id == case_id))

    async def cases_for(self, user_id: int, limit: int = 20, offset: int = 0) -> list[ModCase]:
        """The user's most recent cases, newest first."""
        async with self.db() as session:
            rows = await session.scalars(
                select(ModCase)
                .where(ModCase.user_id == user_id)
                .order_by(ModCase.id.desc())
                .limit(limit)
                .offset(offset)
            )
            return list(rows)

    async def history_page(self, user_id: int, number: int = 1) -> HistoryPage:
        """Page ``number`` (from 1) of the user's cases; out of range gives the nearest one."""
        counts = await self.action_counts(user_id)
        pages = max(1, math.ceil(sum(counts.values()) / HISTORY_PAGE_SIZE))
        number = min(max(number, 1), pages)
        window = self.options.escalation_window_days
        return HistoryPage(
            cases=await self.cases_for(
                user_id, HISTORY_PAGE_SIZE, (number - 1) * HISTORY_PAGE_SIZE
            ),
            counts=counts,
            recent_warns=await self.count_warns(user_id, self.clock() - timedelta(days=window)),
            window_days=window,
            number=number,
            pages=pages,
        )

    async def action_counts(self, user_id: int) -> dict[str, int]:
        async with self.db() as session:
            rows = await session.execute(
                select(ModCase.action, func.count())
                .where(ModCase.user_id == user_id)
                .group_by(ModCase.action)
            )
            return {action: count for action, count in rows}

    async def count_warns(self, user_id: int, since: datetime) -> int:
        async with self.db() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(ModCase)
                .where(
                    ModCase.user_id == user_id,
                    ModCase.action == Action.WARN.value,
                    ModCase.created_at >= since,
                )
            )
        return count or 0

    # --- notifications -------------------------------------------------------------------

    async def notify(self, user: discord.abc.User, case: ModCase, guild: discord.Guild) -> bool:
        """DM the user about ``case``. Returns whether the DM was delivered."""
        verb = DM_VERBS.get(Action(case.action), "punished")
        fields: list[Field] = [("Reason", case.reason, False)]
        if case.duration_seconds:
            duration = timedelta(seconds=case.duration_seconds)
            until = as_utc(case.created_at) + duration
            fields.append(
                ("Duration", Trusted(f"{format_duration(duration)} (until {timestamp(until)})"))
            )
        fields.append(("Case", Trusted(f"#{case.id}"), True))
        embed = make_embed(
            f"You were {verb} on {guild.name}",
            self.options.appeal_message,
            colour=ACTION_COLOURS.get(Action(case.action), Colour.WARNING),
            fields=fields,
        )
        try:
            await user.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            return False
        return True

    async def log_case(self, case: ModCase, user: discord.abc.User | None = None) -> None:
        await self.bot.modlog.send(
            LogChannel.MOD,
            title=case_title(case),
            fields=case_fields(case),
            colour=ACTION_COLOURS.get(Action(case.action), Colour.LOG),
            user=user,
        )

    # --- actions -------------------------------------------------------------------------

    async def _run(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: AnyUser,
        action: Action,
        reason: str,
        *,
        duration: timedelta | None = None,
        automatic: bool = False,
        dm: bool = True,
        apply: Callable[[ModCase], Awaitable[object]] | None = None,
    ) -> ActionResult:
        """Create the case, DM the user, run the Discord action and log it.

        The DM goes out before the action, since kicked or banned users can no longer be
        reached. If the action fails the case is deleted again and the error propagates.
        """
        case = await self.create_case(
            guild_id=guild.id,
            action=action,
            user=target,
            moderator_id=actor.id,
            reason=reason,
            duration=duration,
            automatic=automatic,
        )
        dm_sent = await self.notify(target, case, guild) if dm else None
        if apply is not None:
            try:
                await apply(case)
            except Exception:
                await self._delete_case(case.id)
                raise
        if dm_sent is not None:
            await self._set_dm_sent(case, dm_sent)
        self._report_destructive(guild, actor, action)
        await self.log_case(case, target)
        return ActionResult(case=case, dm_sent=dm_sent)

    def _report_destructive(
        self, guild: discord.Guild, actor: discord.Member, action: Action
    ) -> None:
        """Tell antiraid who is behind a kick or ban. In the audit log the bot is the actor,
        and the bot is trusted, so staff could otherwise empty the server through it."""
        if action in DESTRUCTIVE_ACTIONS and actor.id != guild.me.id:
            self.bot.dispatch("staff_destructive_action", guild, actor, DESTRUCTIVE_ACTIONS[action])

    async def warn(
        self, guild: discord.Guild, actor: discord.Member, target: discord.Member, reason: str
    ) -> ActionResult:
        ensure_can_act_on(actor, target, guild.me)
        result = await self._run(guild, actor, target, Action.WARN, reason)
        result.escalation, result.escalation_error = await self._escalate(
            guild, target, result.case
        )
        if result.escalation is not None:
            self._report_destructive(guild, actor, Action(result.escalation.case.action))
        return result

    async def _escalate(
        self, guild: discord.Guild, target: discord.Member, warn_case: ModCase
    ) -> tuple[ActionResult | None, str | None]:
        """Apply the escalation step reached by the target's recent warnings, if any."""
        window = self.options.escalation_window_days
        since = self.clock() - timedelta(days=window)
        count = await self.count_warns(target.id, since)
        step = escalation_step(count, self.options.escalation)
        if step is None:
            return None, None
        me = guild.me
        reason = f"Automatic: {count} warnings in {window} days (latest: case #{warn_case.id})."
        try:
            if step.action == "timeout":
                result = await self.timeout(
                    guild, me, target, step_duration(step), reason, automatic=True
                )
            elif step.action == "kick":
                result = await self.kick(guild, me, target, reason, automatic=True)
            else:
                result = await self.ban(
                    guild, me, target, reason, duration=step_duration(step), automatic=True
                )
        except UserFacingError as exc:
            return None, str(exc)
        except discord.HTTPException as exc:
            log.warning("Escalation after case %s failed: HTTP %s", warn_case.id, exc.status)
            return None, f"Discord refused the action (HTTP {exc.status})."
        return result, None

    async def timeout(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: discord.Member,
        duration: timedelta,
        reason: str,
        *,
        automatic: bool = False,
    ) -> ActionResult:
        ensure_can_act_on(actor, target, guild.me)
        if duration > MAX_TIMEOUT:
            raise UserFacingError("A timeout can last at most 28 days.")

        async def apply(case: ModCase) -> None:
            await target.timeout(duration, reason=audit_reason(case.id, reason, actor))

        return await self._run(
            guild,
            actor,
            target,
            Action.TIMEOUT,
            reason,
            duration=duration,
            automatic=automatic,
            apply=apply,
        )

    async def untimeout(
        self, guild: discord.Guild, actor: discord.Member, target: discord.Member, reason: str
    ) -> ActionResult:
        ensure_can_act_on(actor, target, guild.me)
        if not target.is_timed_out():
            raise UserFacingError("This member is not timed out.")

        async def apply(case: ModCase) -> None:
            await target.timeout(None, reason=audit_reason(case.id, reason, actor))

        return await self._run(guild, actor, target, Action.UNTIMEOUT, reason, apply=apply)

    async def kick(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: discord.Member,
        reason: str,
        *,
        automatic: bool = False,
    ) -> ActionResult:
        ensure_can_act_on(actor, target, guild.me)

        async def apply(case: ModCase) -> None:
            await target.kick(reason=audit_reason(case.id, reason, actor))

        return await self._run(
            guild, actor, target, Action.KICK, reason, automatic=automatic, apply=apply
        )

    async def ban(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: AnyUser,
        reason: str,
        *,
        duration: timedelta | None = None,
        delete_message_days: int = 0,
        automatic: bool = False,
    ) -> ActionResult:
        """Ban ``target`` (a member or any user). With ``duration`` the ban is lifted later
        by the expiry task; without it any pending expiry is cancelled."""
        ensure_can_act_on(actor, target, guild.me)

        async def apply(case: ModCase) -> None:
            await guild.ban(
                target,
                reason=audit_reason(case.id, reason, actor),
                delete_message_seconds=delete_message_days * 86_400,
            )
            if duration is None:
                await self.clear_tempban(guild.id, target.id)
            else:
                await self.schedule_unban(guild.id, target.id, case.id, case.created_at + duration)

        return await self._run(
            guild,
            actor,
            target,
            Action.BAN,
            reason,
            duration=duration,
            automatic=automatic,
            # Users outside the server usually cannot receive DMs from the bot.
            dm=isinstance(target, discord.Member),
            apply=apply,
        )

    async def softban(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: discord.Member,
        reason: str,
        *,
        delete_message_days: int = 1,
    ) -> ActionResult:
        """Kick that also deletes recent messages: ban, then unban right away."""
        ensure_can_act_on(actor, target, guild.me)

        async def apply(case: ModCase) -> None:
            text = audit_reason(case.id, reason, actor)
            await guild.ban(
                target, reason=text, delete_message_seconds=max(delete_message_days, 1) * 86_400
            )
            await guild.unban(target, reason=text)

        return await self._run(guild, actor, target, Action.SOFTBAN, reason, apply=apply)

    async def unban(
        self, guild: discord.Guild, actor: discord.Member, user: discord.abc.User, reason: str
    ) -> ActionResult:
        ensure_can_act_on(actor, user, guild.me)
        try:
            await guild.fetch_ban(user)
        except discord.NotFound:
            raise UserFacingError("This user is not banned.") from None

        async def apply(case: ModCase) -> None:
            await guild.unban(user, reason=audit_reason(case.id, reason, actor))
            await self.clear_tempban(guild.id, user.id)

        return await self._run(guild, actor, user, Action.UNBAN, reason, dm=False, apply=apply)

    async def note(
        self, guild: discord.Guild, actor: discord.Member, user: discord.abc.User, text: str
    ) -> ActionResult:
        """A staff-only note: stored as a case, logged, never sent to the user."""
        ensure_can_act_on(actor, user, guild.me)
        return await self._run(guild, actor, user, Action.NOTE, text, dm=False)

    # --- temporary bans ------------------------------------------------------------------

    async def schedule_unban(
        self, guild_id: int, user_id: int, case_id: int, expires_at: datetime
    ) -> None:
        async with self.db() as session, session.begin():
            row = await session.scalar(
                select(TempBan).where(TempBan.guild_id == guild_id, TempBan.user_id == user_id)
            )
            if row is None:
                row = TempBan(guild_id=guild_id, user_id=user_id)
                session.add(row)
            row.case_id = case_id
            row.expires_at = expires_at

    async def clear_tempban(self, guild_id: int, user_id: int) -> None:
        async with self.db() as session, session.begin():
            await session.execute(
                delete(TempBan).where(TempBan.guild_id == guild_id, TempBan.user_id == user_id)
            )

    async def due_tempbans(self, guild_id: int) -> list[TempBan]:
        async with self.db() as session:
            rows = await session.scalars(
                select(TempBan)
                .where(TempBan.guild_id == guild_id, TempBan.expires_at <= self.clock())
                .order_by(TempBan.expires_at)
            )
            return list(rows)

    async def _delete_tempban(self, row_id: int) -> None:
        async with self.db() as session, session.begin():
            await session.execute(delete(TempBan).where(TempBan.id == row_id))

    async def expire_tempbans(self, guild: discord.Guild) -> int:
        """Lift temporary bans whose time is up. Returns how many were lifted.

        Bans are stored in the database, so ones that expired while the bot was offline
        are lifted on the next run. A ban that was replaced since (the audit reason no
        longer starts with its case number) is left in place. Failures are retried on
        the next run.
        """
        lifted = 0
        for row in await self.due_tempbans(guild.id):
            target = discord.Object(id=row.user_id)
            try:
                ban = await guild.fetch_ban(target)
            except discord.NotFound:
                await self._delete_tempban(row.id)
                continue
            except discord.HTTPException as exc:
                log.warning("Could not check ban for case %s: HTTP %s", row.case_id, exc.status)
                continue
            if not is_own_ban(ban.reason, row.case_id):
                await self._delete_tempban(row.id)
                continue
            reason = f"Temporary ban from case #{row.case_id} expired."
            try:
                await guild.unban(target, reason=truncate(reason, AUDIT_REASON_LIMIT))
            except discord.NotFound:
                await self._delete_tempban(row.id)
                continue
            except discord.HTTPException as exc:
                log.warning("Could not lift ban of case %s: HTTP %s", row.case_id, exc.status)
                continue
            await self._delete_tempban(row.id)
            case = await self.create_case(
                guild_id=guild.id,
                action=Action.UNBAN,
                user=ban.user,
                moderator_id=guild.me.id,
                reason=reason,
                automatic=True,
            )
            await self.log_case(case, ban.user)
            lifted += 1
        return lifted

    # --- locks ---------------------------------------------------------------------------

    async def _saved(
        self, scope: LockScope, guild_id: int, channel_id: int | None = None
    ) -> list[SavedOverwrite]:
        query = select(SavedOverwrite).where(
            SavedOverwrite.scope == scope.value, SavedOverwrite.guild_id == guild_id
        )
        if channel_id is not None:
            query = query.where(SavedOverwrite.channel_id == channel_id)
        async with self.db() as session:
            return list(await session.scalars(query.order_by(SavedOverwrite.id)))

    async def lockdown_active(self, guild_id: int) -> bool:
        return bool(await self._saved(LockScope.SERVER, guild_id))

    def _check_bot_can_lock(self, guild: discord.Guild) -> None:
        missing = missing_lock_permissions(guild.me.guild_permissions)
        if missing:
            names = ", ".join(name.replace("_", " ").title() for name in missing)
            raise UserFacingError(f"The bot is missing these permissions: {names}.")

    async def _lock(
        self,
        scope: LockScope,
        guild: discord.Guild,
        pairs: list[tuple[discord.abc.GuildChannel, discord.Role]],
        actor_id: int,
        reason: str,
    ) -> LockResult:
        """Save the current overwrites of ``pairs``, then deny the lock permissions.

        Everything is saved before the first change, so an interrupted lock can still be
        undone completely.
        """
        saved: dict[tuple[int, int], SavedOverwrite] = {}
        async with self.db() as session, session.begin():
            for channel, role in pairs:
                current = channel.overwrites.get(role)
                allow, deny = current.pair() if current is not None else (None, None)
                row = SavedOverwrite(
                    scope=scope.value,
                    guild_id=guild.id,
                    channel_id=channel.id,
                    target_id=role.id,
                    existed=current is not None,
                    allow=allow.value if allow is not None else 0,
                    deny=deny.value if deny is not None else 0,
                    created_by=actor_id,
                    created_at=self.clock(),
                )
                session.add(row)
                saved[(channel.id, role.id)] = row

        result = LockResult()
        for channel, role in pairs:
            new = lock_overwrite(channel.overwrites_for(role))
            try:
                await channel.set_permissions(role, overwrite=new, reason=reason)
            except discord.HTTPException as exc:
                log.warning("Could not lock channel %s: HTTP %s", channel.id, exc.status)
                await self._delete_saved([saved[(channel.id, role.id)].id])
                if channel not in result.failed:
                    result.failed.append(channel)
                continue
            if channel not in result.changed:
                result.changed.append(channel)
        result.changed = [c for c in result.changed if c not in result.failed]
        return result

    async def _delete_saved(self, ids: list[int]) -> None:
        if not ids:
            return
        async with self.db() as session, session.begin():
            await session.execute(delete(SavedOverwrite).where(SavedOverwrite.id.in_(ids)))

    async def _restore(
        self, guild: discord.Guild, rows: list[SavedOverwrite], reason: str
    ) -> UnlockResult:
        result = UnlockResult()
        done: list[int] = []
        for row in rows:
            channel = guild.get_channel(row.channel_id)
            role = guild.get_role(row.target_id)
            if channel is None or role is None:
                result.gone += 1
                done.append(row.id)
                continue
            try:
                await channel.set_permissions(
                    role, overwrite=overwrite_from_saved(row), reason=reason
                )
            except discord.HTTPException as exc:
                log.warning("Could not restore channel %s: HTTP %s", channel.id, exc.status)
                result.failed += 1
                continue
            result.restored += 1
            done.append(row.id)
        await self._delete_saved(done)
        return result

    async def lockdown(
        self,
        guild: discord.Guild,
        *,
        reason: str,
        actor: discord.abc.User | None = None,
    ) -> LockResult:
        """Lock every channel that ``@everyone`` or the member role can see.

        Meant to be called by other modules too (antiraid): ``actor=None`` means the bot
        acted on its own. The previous overwrites are stored and :meth:`unlockdown`
        restores them exactly. Raises :class:`UserFacingError` if a lockdown is already
        active or the bot lacks permissions.
        """
        actor = actor or guild.me
        async with self._lock_mutex:
            if await self.lockdown_active(guild.id):
                raise UserFacingError("A server lockdown is already active.")
            self._check_bot_can_lock(guild)
            roles = lock_roles(guild, self.bot.settings_store.get("roles.member"))
            pairs = [
                (channel, role)
                for channel in lockable_channels(guild)
                for role in roles
                if channel.permissions_for(role).view_channel
            ]
            if not pairs:
                raise UserFacingError("There are no channels to lock.")
            audit = truncate(f"Lockdown: {reason} (by {actor})", AUDIT_REASON_LIMIT)
            result = await self._lock(LockScope.SERVER, guild, pairs, actor.id, audit)

        await self.bot.modlog.send(
            LogChannel.MOD,
            title="Server lockdown",
            colour=Colour.ERROR,
            fields=[
                ("Moderator", Trusted(f"<@{actor.id}>"), True),
                ("Channels locked", Trusted(str(len(result.changed))), True),
                ("Failed", Trusted(str(len(result.failed))), True),
                ("Reason", reason, False),
            ],
        )
        return result

    async def unlockdown(
        self,
        guild: discord.Guild,
        *,
        reason: str,
        actor: discord.abc.User | None = None,
    ) -> UnlockResult:
        """Restore every overwrite saved by :meth:`lockdown`.

        Overwrites that could not be restored stay saved, so running it again retries
        them.
        """
        actor = actor or guild.me
        async with self._lock_mutex:
            rows = await self._saved(LockScope.SERVER, guild.id)
            if not rows:
                raise UserFacingError("No server lockdown is active.")
            audit = truncate(f"Lockdown lifted: {reason} (by {actor})", AUDIT_REASON_LIMIT)
            result = await self._restore(guild, rows, audit)

        await self.bot.modlog.send(
            LogChannel.MOD,
            title="Server lockdown lifted",
            colour=Colour.SUCCESS,
            fields=[
                ("Moderator", Trusted(f"<@{actor.id}>"), True),
                ("Overwrites restored", Trusted(str(result.restored)), True),
                ("Failed", Trusted(str(result.failed)), True),
                ("Reason", reason, False),
            ],
        )
        return result

    async def lock_channel(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, reason: str
    ) -> LockResult:
        guild = channel.guild
        async with self._lock_mutex:
            if await self._saved(LockScope.SERVER, guild.id, channel.id):
                raise UserFacingError(
                    "This channel is part of the server lockdown. Use /unlockdown first."
                )
            if await self._saved(LockScope.CHANNEL, guild.id, channel.id):
                raise UserFacingError("This channel is already locked.")
            self._check_bot_can_lock(guild)
            roles = lock_roles(guild, self.bot.settings_store.get("roles.member"))
            pairs = [(channel, role) for role in roles]
            audit = truncate(f"Channel lock: {reason} (by {actor})", AUDIT_REASON_LIMIT)
            result = await self._lock(LockScope.CHANNEL, guild, pairs, actor.id, audit)
        if result.failed:
            raise UserFacingError("The bot could not change this channel's permissions.")
        await self.bot.modlog.send(
            LogChannel.MOD,
            title="Channel locked",
            colour=Colour.WARNING,
            fields=[
                ("Channel", Trusted(f"<#{channel.id}>"), True),
                ("Moderator", Trusted(f"<@{actor.id}>"), True),
                ("Reason", reason, False),
            ],
        )
        return result

    async def unlock_channel(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, reason: str
    ) -> UnlockResult:
        guild = channel.guild
        async with self._lock_mutex:
            if await self._saved(LockScope.SERVER, guild.id, channel.id):
                raise UserFacingError(
                    "This channel is part of the server lockdown. Use /unlockdown instead."
                )
            rows = await self._saved(LockScope.CHANNEL, guild.id, channel.id)
            if not rows:
                raise UserFacingError("This channel was not locked with /lock.")
            audit = truncate(f"Channel unlock: {reason} (by {actor})", AUDIT_REASON_LIMIT)
            result = await self._restore(guild, rows, audit)
        if result.failed:
            raise UserFacingError("The bot could not restore this channel's permissions.")
        await self.bot.modlog.send(
            LogChannel.MOD,
            title="Channel unlocked",
            colour=Colour.SUCCESS,
            fields=[
                ("Channel", Trusted(f"<#{channel.id}>"), True),
                ("Moderator", Trusted(f"<@{actor.id}>"), True),
                ("Reason", reason, False),
            ],
        )
        return result
