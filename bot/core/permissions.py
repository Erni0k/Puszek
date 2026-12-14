"""Staff levels and role hierarchy checks.

Staff levels come from ``roles`` in ``config.yaml`` and are checked in code on every
call. ``default_member_permissions`` on commands only hides them in the Discord UI and
is never relied on.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

import discord
from discord import app_commands

from bot.core.errors import MissingStaffLevelError, UserFacingError

if TYPE_CHECKING:
    from bot.config import RolesConfig
    from bot.core.bot import PuszekBot

T = TypeVar("T")


class StaffLevel(enum.IntEnum):
    NONE = 0
    MODERATOR = 1
    ADMIN = 2


RESERVED_ROLE_MESSAGE = "This role is reserved for staff or onboarding and cannot be used here."

# Permissions that make a role privileged. Such roles cannot be configured as e.g. the
# member role, since that would hand them out to everyone.
ELEVATED_PERMISSIONS = discord.Permissions(
    administrator=True,
    manage_guild=True,
    manage_roles=True,
    manage_channels=True,
    manage_messages=True,
    manage_webhooks=True,
    manage_nicknames=True,
    manage_expressions=True,
    manage_events=True,
    manage_threads=True,
    kick_members=True,
    ban_members=True,
    moderate_members=True,
    mention_everyone=True,
    view_audit_log=True,
    view_guild_insights=True,
    mute_members=True,
    deafen_members=True,
    move_members=True,
)


def staff_level(member: discord.Member, roles: RolesConfig) -> StaffLevel:
    """The member's staff level. The server owner is always admin."""
    if member.guild.owner_id == member.id:
        return StaffLevel.ADMIN
    role_ids = {role.id for role in member.roles}
    if role_ids.intersection(roles.board):
        return StaffLevel.ADMIN
    if role_ids.intersection(roles.moderators):
        return StaffLevel.MODERATOR
    return StaffLevel.NONE


@dataclass(frozen=True, slots=True)
class StaffCheck:
    """The check :func:`require_staff` adds. A class, so the level can be read back."""

    level: StaffLevel

    def passes(self, interaction: discord.Interaction[Any]) -> bool:
        bot: PuszekBot = interaction.client  # type: ignore[assignment]
        member = interaction.user
        return (
            interaction.guild_id == bot.home_guild_id
            and isinstance(member, discord.Member)
            and staff_level(member, bot.config.roles) >= self.level
        )

    async def __call__(self, interaction: discord.Interaction[Any]) -> bool:
        if not self.passes(interaction):
            raise MissingStaffLevelError(self.level)
        return True


def require_staff(level: StaffLevel) -> Callable[[T], T]:
    """App command check: the user needs at least ``level`` in the home guild."""
    return app_commands.check(StaffCheck(level))


def staff_checks(command: Any) -> list[StaffCheck]:
    """The :func:`require_staff` checks on ``command``."""
    return [check for check in getattr(command, "checks", ()) if isinstance(check, StaffCheck)]


def _is_owner(member: discord.Member) -> bool:
    return member.guild.owner_id == member.id


def action_problem(
    actor: discord.Member, target: discord.abc.Snowflake, bot_member: discord.Member
) -> str | None:
    """Why ``actor`` may not act on ``target``, or ``None`` if they may.

    Rules: nobody acts on themselves, the bot or the server owner; the actor (unless
    they are the owner) and the bot must both have a higher top role than the target.
    A target that is not a guild member has no roles, so only identity rules apply.
    """
    if target.id == actor.id:
        return "You cannot do this to yourself."
    if target.id == bot_member.id:
        return "You cannot do this to the bot."
    if not isinstance(target, discord.Member):
        return None
    if _is_owner(target):
        return "You cannot do this to the server owner."
    if not _is_owner(actor) and actor.top_role <= target.top_role:
        return "Your highest role must be above the target's highest role."
    if bot_member.top_role <= target.top_role:
        return "The bot's highest role must be above the target's highest role."
    return None


def can_act_on(
    actor: discord.Member,
    target: discord.abc.Snowflake,
    bot_member: discord.Member | None = None,
) -> bool:
    """Whether ``actor`` may take a moderation action against ``target``.

    ``bot_member`` defaults to ``actor.guild.me``.
    """
    me = bot_member if bot_member is not None else actor.guild.me
    return action_problem(actor, target, me) is None


def ensure_can_act_on(
    actor: discord.Member,
    target: discord.abc.Snowflake,
    bot_member: discord.Member | None = None,
) -> None:
    """Like :func:`can_act_on` but raises :class:`UserFacingError` with the reason."""
    me = bot_member if bot_member is not None else actor.guild.me
    problem = action_problem(actor, target, me)
    if problem:
        raise UserFacingError(problem)


def bot_role_problem(
    role: discord.Role, bot_member: discord.Member, reserved: Collection[int]
) -> str | None:
    """Why the bot may not hand out ``role`` on its own, or ``None``.

    Checked when a member asks for a role (panels, onboarding): ``reserved`` roles
    (:func:`staff_role_ids` or :func:`reserved_role_ids`), ``@everyone``, managed
    (integration) roles, roles with elevated permissions and roles at or above the
    bot's highest role are refused. Permissions can change after a role was configured,
    so callers check again on every assignment.
    """
    if role.id in reserved:
        return RESERVED_ROLE_MESSAGE
    if role.is_default():
        return "@everyone cannot be used here."
    if role.managed:
        return "Roles managed by an integration cannot be used here."
    if role.permissions.value & ELEVATED_PERMISSIONS.value:
        return "This role has elevated permissions and cannot be used here."
    if role >= bot_member.top_role:
        return "The role must be below the bot's highest role."
    return None


def role_assignment_problem(
    role: discord.Role,
    actor: discord.Member,
    bot_member: discord.Member,
    reserved: Collection[int],
) -> str | None:
    """Why ``role`` may not be configured for the bot to hand out, or ``None``.

    Like :func:`bot_role_problem`, plus the role must be below the actor's own highest
    role (unless the actor is the server owner).
    """
    problem = bot_role_problem(role, bot_member, reserved)
    if problem is None and not _is_owner(actor) and role >= actor.top_role:
        return "The role must be below your highest role."
    return problem


def staff_role_ids(roles: RolesConfig) -> set[int]:
    """Roles that grant a staff level. The bot must never hand them out: staff levels come
    from role IDs, so a staff role is privileged even without Discord permissions."""
    return {*roles.board, *roles.moderators}


def reserved_role_ids(bot: PuszekBot) -> set[int]:
    """Roles that must never be self-assignable: staff roles, the member role and the
    newcomer (quarantine) role. The last two would bypass onboarding.
    """
    ids = staff_role_ids(bot.config.roles)
    for key in ("roles.member", "roles.newcomer"):
        value = bot.settings_store.get(key)
        if value is not None:
            ids.add(int(value))
    return ids
