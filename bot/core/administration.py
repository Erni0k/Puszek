"""Changing runtime settings and module states. Shared by /config, /module and the panel."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import discord

from bot.core.errors import InvalidInputError, UserFacingError
from bot.core.modules import PROTECTED_MODULES, module_of
from bot.core.permissions import role_assignment_problem, staff_role_ids
from bot.core.settings import (
    SettingError,
    SettingSpec,
    SettingType,
    SettingValue,
    get_spec,
    parse_value,
)

if TYPE_CHECKING:
    from collections.abc import Collection

    from bot.core.bot import PuszekBot

LOG_CHANNEL_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True
)


class _Unchecked:
    """Marker for "do not compare with the current value"."""


UNCHECKED: Final = _Unchecked()

# Check and write as one step, so a change based on an old value cannot slip in between.
_settings_lock = asyncio.Lock()


class SettingConflictError(UserFacingError):
    """The setting changed since the caller read it."""


@dataclass(frozen=True, slots=True)
class SettingChange:
    spec: SettingSpec
    before: SettingValue
    after: SettingValue


@dataclass(frozen=True, slots=True)
class ModuleChange:
    name: str
    before: bool
    after: bool
    synced: bool


def validate_channel(
    channel: object, guild: discord.Guild, bot_member: discord.Member
) -> discord.TextChannel:
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id:
        raise SettingError("That is not a text channel on this server.")
    perms = channel.permissions_for(bot_member)
    if not perms.is_superset(LOG_CHANNEL_PERMISSIONS):
        raise SettingError(
            "The bot needs View Channel, Send Messages and Embed Links in that channel."
        )
    return channel


def validate_role(
    role: discord.Role | None,
    actor: discord.Member,
    bot_member: discord.Member,
    staff_roles: set[int],
) -> discord.Role:
    if role is None:
        raise SettingError("That role does not exist on this server.")
    problem = role_assignment_problem(role, actor, bot_member, staff_roles)
    if problem:
        raise SettingError(problem)
    return role


def resolve_value(
    spec: SettingSpec,
    raw: str,
    guild: discord.Guild,
    actor: discord.Member,
    staff_roles: set[int],
) -> SettingValue:
    """Parse and validate a setting value against the guild. Raises SettingError."""
    value = parse_value(spec, raw)
    if value is None:
        return None
    if spec.type is SettingType.CHANNEL:
        validate_channel(guild.get_channel(int(value)), guild, guild.me)
    elif spec.type is SettingType.ROLE:
        validate_role(guild.get_role(int(value)), actor, guild.me, staff_roles)
    return value


def find_spec(key: str) -> SettingSpec:
    try:
        return get_spec(key)
    except SettingError as error:
        raise InvalidInputError(str(error)) from error


def _check_unchanged(bot: PuszekBot, spec: SettingSpec, expected: object) -> SettingValue:
    current = bot.settings_store.get(spec.key)
    if expected is not UNCHECKED and expected != current:
        raise SettingConflictError(
            f"`{spec.key}` was changed by someone else in the meantime. Load it again."
        )
    return current


async def change_setting(
    bot: PuszekBot,
    actor: discord.Member,
    key: str,
    raw: str,
    *,
    expected: SettingValue | _Unchecked = UNCHECKED,
) -> SettingChange:
    """Validate ``raw`` for ``key`` and store it. ``expected`` must equal the current value."""
    spec = find_spec(key)
    try:
        value = resolve_value(spec, raw, actor.guild, actor, staff_role_ids(bot.config.roles))
    except SettingError as error:
        raise InvalidInputError(str(error)) from error
    async with _settings_lock:
        before = _check_unchanged(bot, spec, expected)
        await bot.settings_store.set(spec.key, value, actor_id=actor.id)
    return SettingChange(spec, before, value)


async def reset_setting(
    bot: PuszekBot, key: str, *, expected: SettingValue | _Unchecked = UNCHECKED
) -> SettingChange | None:
    """Remove the override of ``key``. ``None`` if there was none."""
    spec = find_spec(key)
    async with _settings_lock:
        before = _check_unchanged(bot, spec, expected)
        if not await bot.settings_store.reset(spec.key):
            return None
    return SettingChange(spec, before, bot.settings_store.get(spec.key))


def available_modules(bot: PuszekBot) -> list[str]:
    names = {module_of(cog) for cog in bot.cogs.values()}
    return sorted(name for name in names if name)


def check_module(bot: PuszekBot, name: str, protected: Collection[str] = PROTECTED_MODULES) -> str:
    """The normalised module name. Raises for unknown and ``protected`` modules."""
    name = name.strip().lower()
    if name not in available_modules(bot):
        raise InvalidInputError("Unknown module. Use /module list to see modules.")
    if name in protected:
        raise InvalidInputError(f"The {name} module cannot be turned off or on.")
    return name


async def change_module(
    bot: PuszekBot,
    actor: discord.Member,
    name: str,
    enabled: bool,
    *,
    protected: Collection[str] = PROTECTED_MODULES,
) -> ModuleChange:
    """Turn a module on or off. ``synced`` is ``False`` if Discord kept the old command list."""
    module = check_module(bot, name, protected)
    before = bot.modules.is_enabled(module)
    synced = await bot.set_module_enabled(module, enabled, actor_id=actor.id)
    return ModuleChange(module, before, enabled, synced)
