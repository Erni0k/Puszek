"""The Puszek bot class."""

from __future__ import annotations

import asyncio
import logging
import pkgutil
import sys

import aiohttp
import discord
from discord.ext import commands

from bot import __version__, cogs
from bot.config import BotConfig, Settings
from bot.core.cooldowns import Cooldowns
from bot.core.errors import report_error
from bot.core.http import HttpClient
from bot.core.modlog import ModLog
from bot.core.modules import ModuleRegistry, command_module
from bot.core.settings import SettingsStore
from bot.core.tree import PuszekTree
from bot.db.base import create_engine, create_session_factory

log = logging.getLogger(__name__)

ALLOWED_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True)


def build_intents() -> discord.Intents:
    """Only the intents the bot needs.

    Guild messages, webhooks and integrations feed the logging module's events;
    moderation delivers audit log entries (anti-nuke) and bans.
    """
    intents = discord.Intents.none()
    intents.guilds = True
    intents.members = True
    intents.guild_messages = True
    intents.message_content = True
    intents.webhooks = True
    intents.integrations = True
    intents.moderation = True
    return intents


def discover_cogs() -> list[str]:
    """Return extension names for every cog module or package in ``bot/cogs``."""
    return sorted(
        f"{cogs.__name__}.{module.name}"
        for module in pkgutil.iter_modules(cogs.__path__)
        if not module.name.startswith("_")
    )


class PuszekBot(commands.Bot):
    def __init__(self, settings: Settings, config: BotConfig) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=build_intents(),
            allowed_mentions=ALLOWED_MENTIONS,
            help_command=None,
            tree_cls=PuszekTree,
        )
        self.settings = settings
        self.config = config
        self.version = __version__
        self.started_at = discord.utils.utcnow()
        self.engine = create_engine(settings.database_url)
        self.db = create_session_factory(self.engine)
        self.settings_store = SettingsStore(self.db, config)
        self.modules = ModuleRegistry(self.db)
        self._module_lock = asyncio.Lock()
        self.modlog = ModLog(self)
        self.cooldowns = Cooldowns(self)
        self.web = HttpClient(
            [*config.http.allowed_domains, *settings.heartbeat_hosts()],
            config.http.max_response_bytes,
            user_agent=f"Puszek/{__version__}",
        )

    @property
    def secrets(self) -> list[str]:
        """Values that must never appear in logs or messages."""
        return self.settings.secret_values()

    @property
    def home_guild_id(self) -> int:
        return self.settings.guild_id

    async def load_cogs(self) -> None:
        for name in discover_cogs():
            await self.load_extension(name)
            log.info("Loaded cog %s", name)

    async def load_state(self) -> None:
        """Load runtime settings and module states. Run migrations first."""
        await self.settings_store.load()
        await self.modules.load()

    async def setup_hook(self) -> None:
        await self.load_state()
        await self.load_cogs()
        await self.sync_commands()

    async def sync_commands(self) -> None:
        """Show the commands of enabled modules on the home guild and hide the others."""
        guild = discord.Object(id=self.home_guild_id)
        self.tree.clear_commands(guild=guild)
        for command in self.tree.get_commands():
            if self.modules.is_enabled(command_module(command)):
                self.tree.add_command(command, guild=guild)
        synced = await self.tree.sync(guild=guild)
        log.info("Synced %d application commands to home guild", len(synced))

    async def set_module_enabled(self, module: str, enabled: bool, *, actor_id: int) -> bool:
        """Store a module's state and update the command list on Discord.

        Returns ``False`` if the state was saved but Discord did not take the new list. One
        change runs at a time, so an older list cannot overwrite a newer one.
        """
        async with self._module_lock:
            await self.modules.set_enabled(module, enabled, actor_id=actor_id)
            try:
                await self.sync_commands()
            except (discord.DiscordException, aiohttp.ClientError, OSError) as error:
                await report_error(self, error, f"command sync for module {module}")
                return False
        return True

    async def leave_if_foreign(self, guild: discord.Guild) -> bool:
        """Leave ``guild`` unless it is the configured home guild."""
        if guild.id == self.home_guild_id:
            return False
        log.warning("Leaving foreign guild %s (%s)", guild.id, guild.name)
        await guild.leave()
        return True

    async def on_ready(self) -> None:
        for guild in list(self.guilds):
            await self.leave_if_foreign(guild)
        log.info("Ready as %s (%s)", self.user, getattr(self.user, "id", "?"))

    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self.leave_if_foreign(guild)

    async def on_message(self, message: discord.Message) -> None:
        """Do nothing: every command is a slash command. The default would parse messages
        that mention the bot and log an error quoting their text. Cog listeners still run."""

    async def on_error(self, event_method: str, /, *args: object, **kwargs: object) -> None:
        error = sys.exc_info()[1]
        if error is None:
            return
        try:
            await report_error(self, error, f"event {event_method}")
        except Exception:
            log.exception("Failed to report an error")

    async def close(self) -> None:
        await super().close()
        await self.web.close()
        await self.engine.dispose()
