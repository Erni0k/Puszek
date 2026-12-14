"""Command tree with the global checks that run before every app command."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands

from bot.core.errors import (
    CooldownActiveError,
    ModuleDisabledError,
    UserFacingError,
    handle_interaction_error,
)
from bot.core.modules import module_of
from bot.core.permissions import staff_checks

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


class PuszekTree(app_commands.CommandTree):
    """Runs on every app command: home guild only, module enabled, per-user cooldown."""

    client: PuszekBot

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        bot = self.client
        if interaction.guild_id != bot.home_guild_id:
            raise UserFacingError("This bot only works on its home server.")

        command = interaction.command
        binding = getattr(command, "binding", None)
        if binding is not None and not bot.modules.is_enabled_for(binding):
            raise ModuleDisabledError(module_of(binding))

        if interaction.type is discord.InteractionType.autocomplete:
            return self.may_autocomplete(interaction)
        retry_after = bot.cooldowns.commands.hit(interaction.user.id)
        if retry_after:
            raise CooldownActiveError(retry_after)
        return True

    def may_autocomplete(self, interaction: discord.Interaction[Any]) -> bool:
        """Discord does not run command checks for autocomplete, so staff commands would show
        their suggestions (setting names, backups) to anyone who can see the command."""
        if not all(check.passes(interaction) for check in staff_checks(interaction.command)):
            return False
        return not self.client.cooldowns.autocomplete.hit(interaction.user.id)

    async def on_error(
        self, interaction: discord.Interaction[Any], error: app_commands.AppCommandError
    ) -> None:
        if interaction.type is discord.InteractionType.autocomplete:
            return
        await handle_interaction_error(interaction, error)
