"""Anti-raid and anti-nuke detectors. Pure logic, testable without Discord."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Collection, Hashable
from dataclasses import dataclass
from typing import Any

import discord

Clock = Callable[[], float]

# Audit log actions that count towards the anti-nuke limit.
DESTRUCTIVE_ACTIONS = {
    discord.AuditLogAction.channel_delete: "channel deleted",
    discord.AuditLogAction.role_delete: "role deleted",
    discord.AuditLogAction.ban: "member banned",
    discord.AuditLogAction.kick: "member kicked",
}

# A raid alert is not repeated within this many seconds.
RAID_COOLDOWN_SECONDS = 600


class JoinSpikeDetector:
    """Detects ``count`` joins within ``window`` seconds. Fires once per spike and then
    stays quiet for :data:`RAID_COOLDOWN_SECONDS`. Counts accounts, not joins, so one
    person leaving and rejoining cannot lock the server down."""

    def __init__(self, clock: Clock = time.monotonic) -> None:
        self.clock = clock
        self._joins: deque[tuple[float, int]] = deque(maxlen=1000)
        self._fired_at: float | None = None

    def record(self, member_id: int, *, count: int, window: float) -> list[int] | None:
        """Record a join. Returns the IDs that joined in the window when a spike starts."""
        now = self.clock()
        self._joins.append((now, member_id))
        while self._joins and now - self._joins[0][0] > window:
            self._joins.popleft()
        joined = list(dict.fromkeys(joined_id for _, joined_id in self._joins))
        if len(joined) < count:
            return None
        if self._fired_at is not None and now - self._fired_at < RAID_COOLDOWN_SECONDS:
            return None
        self._fired_at = now
        return joined

    def reset(self) -> None:
        self._joins.clear()
        self._fired_at = None


class ActionLimiter:
    """Counts actions per actor in a sliding window. :meth:`record` returns ``True`` once
    when the actor goes over the limit; later actions in the same window return
    ``False`` again so the response runs only once."""

    def __init__(self, clock: Clock = time.monotonic) -> None:
        self.clock = clock
        self._events: dict[Hashable, deque[float]] = {}
        self._tripped: dict[Hashable, float] = {}

    def count(self, actor: Hashable, window: float) -> int:
        now = self.clock()
        return sum(1 for t in self._events.get(actor, ()) if now - t <= window)

    def record(self, actor: Hashable, *, limit: int, window: float) -> bool:
        now = self.clock()
        events = self._events.setdefault(actor, deque(maxlen=500))
        events.append(now)
        while events and now - events[0] > window:
            events.popleft()
        if len(self._events) > 2000:
            self._events = {k: v for k, v in self._events.items() if v and now - v[-1] <= window}
        if len(events) <= limit:
            return False
        tripped = self._tripped.get(actor)
        if tripped is not None and now - tripped <= window:
            return False
        self._tripped[actor] = now
        return True


def is_trusted(
    user_id: int, *, owner_id: int | None, bot_id: int, trusted_ids: Collection[int]
) -> bool:
    """The owner, Puszek itself and configured IDs are never limited."""
    return user_id in (owner_id, bot_id) or user_id in trusted_ids


@dataclass(frozen=True, slots=True)
class SecurityAlert:
    title: str
    detail: str


def _has_admin(permissions: Any) -> bool:
    return bool(getattr(permissions, "administrator", False))


def security_alert(
    entry: Any, role_lookup: Callable[[int], Any | None] = lambda _id: None
) -> SecurityAlert | None:
    """Alert for an audit log entry that adds a bot, a webhook or Administrator.

    ``entry`` needs ``action``, ``target``, ``before`` and ``after`` like
    :class:`discord.AuditLogEntry`. ``role_lookup`` resolves role IDs (for roles given
    to members) to objects with ``permissions``.
    """
    action = entry.action
    target = entry.target
    target_id = getattr(target, "id", None)
    if action is discord.AuditLogAction.bot_add:
        return SecurityAlert("Bot added", f"Bot: <@{target_id}> ({target_id})")
    if action is discord.AuditLogAction.webhook_create:
        channel = getattr(entry.after, "channel", None)
        where = f" in <#{channel.id}>" if getattr(channel, "id", None) else ""
        return SecurityAlert("Webhook created", f"Webhook {target_id}{where}")
    if action is discord.AuditLogAction.role_create:
        if _has_admin(getattr(entry.after, "permissions", None)):
            return SecurityAlert(
                "Role with Administrator created", f"Role: <@&{target_id}> ({target_id})"
            )
        return None
    if action is discord.AuditLogAction.role_update:
        after = getattr(entry.after, "permissions", None)
        before = getattr(entry.before, "permissions", None)
        if _has_admin(after) and not _has_admin(before):
            return SecurityAlert(
                "Administrator added to a role", f"Role: <@&{target_id}> ({target_id})"
            )
        return None
    if action is discord.AuditLogAction.member_role_update:
        added = getattr(entry.after, "roles", None) or []
        admin_roles = [
            role.id
            for role in added
            if _has_admin(getattr(role, "permissions", None))
            or _has_admin(getattr(role_lookup(role.id), "permissions", None))
        ]
        if admin_roles:
            roles = ", ".join(f"<@&{role_id}>" for role_id in admin_roles)
            return SecurityAlert(
                "Administrator role given to a member", f"Member: <@{target_id}>; role: {roles}"
            )
    return None
