"""Panel API for runtime settings, module states and the guild's channels and roles.

The checks are the ones /config and /module use: both go through
:mod:`bot.core.administration`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import discord
from aiohttp import web
from pydantic import BaseModel, ValidationError

from bot.cogs.panel.audit import record_change
from bot.cogs.panel.schemas import (
    GuildChannel,
    GuildChannelsResponse,
    GuildRole,
    GuildRolesResponse,
    ModulesResponse,
    ModuleStatus,
    ModuleUpdateRequest,
    ModuleUpdateResponse,
    Setting,
    SettingApiValue,
    SettingResetRequest,
    SettingsResponse,
    SettingUpdateRequest,
)
from bot.cogs.panel.server import MODULE, PANEL, USER, PanelError, json_response, require_level
from bot.core.administration import (
    LOG_CHANNEL_PERMISSIONS,
    SettingConflictError,
    available_modules,
    change_module,
    change_setting,
    find_spec,
    reset_setting,
)
from bot.core.errors import UserFacingError
from bot.core.modules import PROTECTED_MODULES
from bot.core.permissions import StaffLevel, role_assignment_problem, staff_role_ids
from bot.core.settings import SPECS, SettingSpec, SettingType, SettingValue
from bot.utils.embeds import truncate

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

# The panel cannot turn itself off: nobody could turn it back on from the panel.
PANEL_PROTECTED_MODULES = PROTECTED_MODULES | {MODULE}
AUDIT_TEXT_LIMIT = 300
# The longest ID /config accepts (bot.core.settings).
MAX_ID_DIGITS = 21
SYNC_FAILED = (
    "The change is saved, but Discord did not update the command list. Retry to send it again."
)


@contextmanager
def answered_as_json() -> Iterator[None]:
    """Expected errors from the shared checks become JSON answers."""
    try:
        yield
    except SettingConflictError as error:
        raise PanelError(409, str(error)) from None
    except UserFacingError as error:
        raise PanelError(400, str(error)) from None


async def read_body[T: BaseModel](request: web.Request, model: type[T]) -> T:
    try:
        return model.model_validate_json(await request.read())
    except ValidationError:
        raise PanelError(400, "The request body is not valid.") from None


def to_api(spec: SettingSpec, value: SettingValue) -> SettingApiValue:
    if value is not None and spec.type in (SettingType.CHANNEL, SettingType.ROLE):
        return str(value)
    return value


def from_api(spec: SettingSpec, value: SettingApiValue) -> SettingValue:
    """An API value as stored, for comparing with the current one."""
    if value is None:
        return None
    if spec.type is SettingType.TEXT and isinstance(value, str):
        return value
    if spec.type is SettingType.INT and isinstance(value, int):
        return value
    if spec.type in (SettingType.CHANNEL, SettingType.ROLE) and isinstance(value, str):
        # Without the length check, int() fails on very long strings.
        if len(value) <= MAX_ID_DIGITS and value.isascii() and value.isdigit():
            return int(value)
    raise PanelError(400, f"`{spec.key}` needs a value of type {spec.type.value}.")


def to_raw(spec: SettingSpec, value: SettingApiValue) -> str:
    """An API value as /config input, so both are parsed the same way."""
    if value is None:
        if spec.type is SettingType.TEXT or not spec.nullable:
            raise PanelError(400, f"`{spec.key}` cannot be empty.")
        return "none"
    return str(from_api(spec, value))


def audit_value(spec: SettingSpec, value: SettingValue) -> dict[str, Any]:
    shown = to_api(spec, value)
    if isinstance(shown, str):
        shown = truncate(shown, AUDIT_TEXT_LIMIT)
    return {"value": shown}


def setting_of(bot: PuszekBot, spec: SettingSpec) -> Setting:
    return Setting(
        key=spec.key,
        section=spec.key.split(".", 1)[0],
        type=spec.type.value,
        description=spec.description,
        value=to_api(spec, bot.settings_store.get(spec.key)),
        default=to_api(spec, spec.default(bot.config)),
        changed=bot.settings_store.is_overridden(spec.key),
        nullable=spec.nullable,
        minimum=spec.minimum,
        maximum=spec.maximum,
        max_length=spec.max_length,
    )


def module_status(bot: PuszekBot, name: str) -> ModuleStatus:
    return ModuleStatus(
        name=name,
        enabled=bot.modules.is_enabled(name),
        protected=name in PANEL_PROTECTED_MODULES,
    )


def home_guild(bot: PuszekBot) -> discord.Guild:
    guild = bot.get_guild(bot.home_guild_id)
    if guild is None:
        raise PanelError(503, "The bot is not connected to the server yet.")
    return guild


@require_level(StaffLevel.MODERATOR)
async def list_settings(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    return json_response(SettingsResponse(settings=[setting_of(bot, s) for s in SPECS.values()]))


@require_level(StaffLevel.ADMIN)
async def update_setting(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    actor = request[USER].member
    body = await read_body(request, SettingUpdateRequest)
    with answered_as_json():
        spec = find_spec(request.match_info["key"])
        change = await change_setting(
            bot, actor, spec.key, to_raw(spec, body.value), expected=from_api(spec, body.previous)
        )
    await record_change(
        bot,
        actor,
        "settings.update",
        spec.key,
        before=audit_value(spec, change.before),
        after=audit_value(spec, change.after),
    )
    return json_response(setting_of(bot, spec))


@require_level(StaffLevel.ADMIN)
async def delete_setting(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    actor = request[USER].member
    body = await read_body(request, SettingResetRequest)
    with answered_as_json():
        spec = find_spec(request.match_info["key"])
        change = await reset_setting(bot, spec.key, expected=from_api(spec, body.previous))
    if change is not None:
        await record_change(
            bot,
            actor,
            "settings.reset",
            spec.key,
            before=audit_value(spec, change.before),
            after=audit_value(spec, change.after),
        )
    return json_response(setting_of(bot, spec))


@require_level(StaffLevel.MODERATOR)
async def list_channels(request: web.Request) -> web.StreamResponse:
    guild = home_guild(request.app[PANEL].bot)
    channels = [
        GuildChannel(
            id=str(channel.id),
            name=channel.name,
            category=channel.category.name if channel.category else None,
            bot_can_post=channel.permissions_for(guild.me).is_superset(LOG_CHANNEL_PERMISSIONS),
        )
        for channel in guild.text_channels
    ]
    return json_response(GuildChannelsResponse(channels=channels))


@require_level(StaffLevel.MODERATOR)
async def list_roles(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    guild = home_guild(bot)
    actor = request[USER].member
    staff_roles = staff_role_ids(bot.config.roles)
    roles = [
        GuildRole(
            id=str(role.id),
            name=role.name,
            color=str(role.color) if role.color.value else None,
            problem=role_assignment_problem(role, actor, guild.me, staff_roles),
        )
        for role in sorted(guild.roles, reverse=True)
        if not role.is_default()
    ]
    return json_response(GuildRolesResponse(roles=roles))


@require_level(StaffLevel.MODERATOR)
async def list_modules(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    modules = [module_status(bot, name) for name in available_modules(bot)]
    return json_response(ModulesResponse(modules=modules))


@require_level(StaffLevel.ADMIN)
async def update_module(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    actor = request[USER].member
    body = await read_body(request, ModuleUpdateRequest)
    with answered_as_json():
        change = await change_module(
            bot, actor, request.match_info["name"], body.enabled, protected=PANEL_PROTECTED_MODULES
        )
    if change.before != change.after:
        await record_change(
            bot,
            actor,
            "modules.update",
            change.name,
            before={"enabled": change.before},
            after={"enabled": change.after},
        )
    state = "enabled" if change.after else "disabled"
    return json_response(
        ModuleUpdateResponse(
            module=module_status(bot, change.name),
            synced=change.synced,
            message=f"Module {change.name} {state}." if change.synced else SYNC_FAILED,
        )
    )


def add_routes(app: web.Application) -> None:
    router = app.router
    router.add_get("/api/settings", list_settings)
    router.add_put("/api/settings/{key}", update_setting)
    router.add_delete("/api/settings/{key}", delete_setting)
    router.add_get("/api/guild/channels", list_channels)
    router.add_get("/api/guild/roles", list_roles)
    router.add_get("/api/modules", list_modules)
    router.add_put("/api/modules/{name}", update_module)
