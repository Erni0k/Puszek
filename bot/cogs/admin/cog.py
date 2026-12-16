"""Bot administration: /config and /module. Admin staff level only."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from bot.core.errors import UserFacingError
from bot.core.modlog import LogChannel
from bot.core.modules import PROTECTED_MODULES, module_of
from bot.core.permissions import (
    StaffLevel,
    require_staff,
    role_assignment_problem,
    staff_role_ids,
)
from bot.core.settings import (
    SPECS,
    SettingError,
    SettingSpec,
    SettingType,
    SettingValue,
    get_spec,
    parse_value,
)
from bot.utils.embeds import Trusted, escape_user_text, info_embed, success_embed, warning_embed

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

LOG_CHANNEL_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True
)


def format_value(spec: SettingSpec, value: SettingValue) -> str:
    """Display form of a value. Text values are escaped by the embed helpers."""
    if value is None:
        return "not set"
    if spec.type is SettingType.CHANNEL:
        return f"<#{value}>"
    if spec.type is SettingType.ROLE:
        return f"<@&{value}>"
    return str(value)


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
    """Parse and validate a /config value against the guild. Raises SettingError."""
    value = parse_value(spec, raw)
    if value is None:
        return None
    if spec.type is SettingType.CHANNEL:
        validate_channel(guild.get_channel(int(value)), guild, guild.me)
    elif spec.type is SettingType.ROLE:
        validate_role(guild.get_role(int(value)), actor, guild.me, staff_roles)
    return value


def setting_choices(current: str) -> list[app_commands.Choice[str]]:
    current = current.lower()
    return [app_commands.Choice(name=key, value=key) for key in SPECS if current in key][:25]


async def key_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    return setting_choices(current)


def _actor(interaction: discord.Interaction[Any]) -> tuple[discord.Guild, discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.guild, interaction.user


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class ConfigGroup(app_commands.Group, name="config", description="View and change bot settings."):
    def __init__(self, cog: Admin) -> None:
        super().__init__()
        self.cog = cog

    @property
    def bot(self) -> PuszekBot:
        return self.cog.bot

    @app_commands.command(name="view", description="Show all settings.")
    @require_staff(StaffLevel.ADMIN)
    async def view(self, interaction: discord.Interaction) -> None:
        store = self.bot.settings_store
        lines = []
        for key, spec in SPECS.items():
            value = format_value(spec, store.get(key))
            if spec.type is SettingType.TEXT:
                value = escape_user_text(value[:80])
            marker = " *(changed)*" if store.is_overridden(key) else ""
            lines.append(f"`{key}`: {value}{marker}")
        embed = info_embed(
            "Settings",
            Trusted("\n".join(lines)),
            footer="Staff roles, cooldowns and the HTTP allowlist are set in config.yaml.",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="set", description="Change a setting.")
    @app_commands.describe(key="Setting name", value="New value; 'none' clears a channel or role")
    @app_commands.autocomplete(key=key_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def set_(
        self,
        interaction: discord.Interaction,
        key: app_commands.Range[str, 1, 100],
        value: app_commands.Range[str, 1, 1000],
    ) -> None:
        guild, actor = _actor(interaction)
        try:
            spec = get_spec(key)
            parsed = resolve_value(spec, value, guild, actor, staff_role_ids(self.bot.config.roles))
        except SettingError as exc:
            raise UserFacingError(str(exc)) from exc
        await self.bot.settings_store.set(spec.key, parsed, actor_id=actor.id)
        fields = [
            ("Key", Trusted(f"`{spec.key}`"), True),
            ("Value", shown_value(spec, format_value(spec, parsed)), True),
        ]
        await interaction.response.send_message(
            embed=success_embed("Setting changed", fields=fields), ephemeral=True
        )
        await self.bot.modlog.send(
            LogChannel.SERVER, title="Setting changed", user=actor, fields=fields
        )

    @app_commands.command(name="reset", description="Revert a setting to the config.yaml value.")
    @app_commands.describe(key="Setting name")
    @app_commands.autocomplete(key=key_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def reset(
        self, interaction: discord.Interaction, key: app_commands.Range[str, 1, 100]
    ) -> None:
        _guild, actor = _actor(interaction)
        try:
            spec = get_spec(key)
        except SettingError as exc:
            raise UserFacingError(str(exc)) from exc
        removed = await self.bot.settings_store.reset(spec.key)
        text = "Reverted to the config.yaml value." if removed else "It was not changed."
        await interaction.response.send_message(
            embed=success_embed(Trusted(f"`{spec.key}`"), text), ephemeral=True
        )
        if removed:
            await self.bot.modlog.send(
                LogChannel.SERVER,
                title="Setting reset",
                user=actor,
                fields=[("Key", Trusted(f"`{spec.key}`"), True)],
            )


def shown_value(spec: SettingSpec, shown: str) -> str:
    """Channel and role mentions are built by the bot; text values stay escaped."""
    return Trusted(shown) if spec.type is not SettingType.TEXT else shown


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class ModuleGroup(app_commands.Group, name="module", description="Enable or disable modules."):
    def __init__(self, cog: Admin) -> None:
        super().__init__()
        self.cog = cog

    @property
    def bot(self) -> PuszekBot:
        return self.cog.bot

    def available(self) -> list[str]:
        names = {module_of(cog) for cog in self.bot.cogs.values()}
        return sorted(name for name in names if name)

    async def module_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=name, value=name)
            for name in self.available()
            if current.lower() in name and name not in PROTECTED_MODULES
        ][:25]

    def _check_module(self, name: str) -> str:
        name = name.strip().lower()
        if name not in self.available():
            raise UserFacingError("Unknown module. Use /module list to see modules.")
        if name in PROTECTED_MODULES:
            raise UserFacingError(f"The {name} module cannot be turned off or on.")
        return name

    @app_commands.command(name="list", description="List modules and their state.")
    @require_staff(StaffLevel.ADMIN)
    async def list_(self, interaction: discord.Interaction) -> None:
        lines = []
        for name in self.available():
            if name in PROTECTED_MODULES:
                state = "always on"
            else:
                state = "enabled" if self.bot.modules.is_enabled(name) else "disabled"
            lines.append(f"`{name}`: {state}")
        await interaction.response.send_message(
            embed=info_embed("Modules", Trusted("\n".join(lines) or "No modules loaded.")),
            ephemeral=True,
        )

    async def _toggle(self, interaction: discord.Interaction, name: str, enabled: bool) -> None:
        _guild, actor = _actor(interaction)
        module = self._check_module(name)
        await interaction.response.defer(ephemeral=True)
        synced = await self.bot.set_module_enabled(module, enabled, actor_id=actor.id)
        state = "enabled" if enabled else "disabled"
        title = Trusted(f"Module `{module}` {state}")
        if synced:
            embed = success_embed(title)
        else:
            embed = warning_embed(
                title,
                "The change is saved, but Discord did not update the command list. "
                "Run the same command again to retry.",
            )
        await interaction.followup.send(embed=embed, ephemeral=True)
        await self.bot.modlog.send(
            LogChannel.SERVER,
            title=title,
            user=actor,
        )

    @app_commands.command(name="enable", description="Enable a module.")
    @app_commands.describe(name="Module name")
    @app_commands.autocomplete(name=module_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def enable(
        self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 100]
    ) -> None:
        await self._toggle(interaction, name, True)

    @app_commands.command(name="disable", description="Disable a module.")
    @app_commands.describe(name="Module name")
    @app_commands.autocomplete(name=module_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def disable(
        self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 100]
    ) -> None:
        await self._toggle(interaction, name, False)


class Admin(commands.Cog):
    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot
        self.config_group = ConfigGroup(self)
        self.module_group = ModuleGroup(self)

    async def cog_load(self) -> None:
        self.bot.tree.add_command(self.config_group)
        self.bot.tree.add_command(self.module_group)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(self.config_group.name)
        self.bot.tree.remove_command(self.module_group.name)
