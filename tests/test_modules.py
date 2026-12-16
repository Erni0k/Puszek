"""Module states and the command list on Discord, down to the HTTP request."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from bot.config import BotConfig, Settings
from bot.core.bot import PuszekBot
from bot.core.errors import ModuleDisabledError
from bot.core.modules import ModuleRegistry, command_module
from bot.db.base import Base

GUILD_ID = 42
FEEDS_COMMANDS = {"cve", "cve-alerts", "feeds"}


class FakeDiscord:
    """Keeps the command list it got last, like Discord does."""

    def __init__(self) -> None:
        self.commands: set[str] = set()
        self.error: Exception | None = None
        self.delays: list[float] = []

    async def put(self, _application_id: int, guild_id: int, payload: list[dict]) -> list:
        assert guild_id == GUILD_ID
        if self.delays:
            await asyncio.sleep(self.delays.pop(0))
        if self.error is not None:
            raise self.error
        self.commands = {command["name"] for command in payload}
        return []


@pytest.fixture
async def bot(tmp_path):
    settings = Settings(
        _env_file=None,
        discord_token="x",
        guild_id=GUILD_ID,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
    )
    bot = PuszekBot(settings, BotConfig())
    async with bot.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    bot._connection.application_id = 1
    bot.modlog.send = AsyncMock()
    bot.wait_until_ready = asyncio.Event().wait  # keeps the background loops waiting
    yield bot
    for name in list(bot.cogs):
        await bot.remove_cog(name)
    await bot.engine.dispose()


@pytest.fixture
def server(bot) -> FakeDiscord:
    fake = FakeDiscord()
    bot.http.bulk_upsert_guild_commands = fake.put
    return fake


async def run_module(bot: PuszekBot, action: str, name: str) -> discord.Embed:
    """Run ``/module <action> <name>`` and return the reply."""
    interaction = MagicMock(user=MagicMock(spec=discord.Member, id=10))
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    group = bot.tree.get_command("module")
    await group.get_command(action).callback(group, interaction, name)
    interaction.followup.send.assert_awaited_once()
    return interaction.followup.send.await_args.kwargs["embed"]


def all_commands(bot: PuszekBot) -> set[str]:
    return {command.name for command in bot.tree.get_commands()}


async def test_every_command_belongs_to_a_module(bot) -> None:
    await bot.load_cogs()
    modules = {command.name: command_module(command) for command in bot.tree.get_commands()}
    assert None not in modules.values()
    assert {name for name, module in modules.items() if module == "feeds"} == FEEDS_COMMANDS


def test_context_menu_belongs_to_a_module() -> None:
    async def report(interaction: discord.Interaction, message: discord.Message) -> None: ...

    report.__module__ = "bot.cogs.moderation.cog"
    menu = app_commands.ContextMenu(name="Report", callback=report)
    assert command_module(menu) == "moderation"


async def test_startup_leaves_out_commands_of_disabled_modules(bot, server) -> None:
    await ModuleRegistry(bot.db).set_enabled("feeds", False)
    await bot.setup_hook()
    assert server.commands
    assert all_commands(bot) - server.commands == FEEDS_COMMANDS


async def test_toggle_hides_and_shows_commands(bot, server) -> None:
    await bot.setup_hook()
    await run_module(bot, "disable", "feeds")
    assert all_commands(bot) - server.commands == FEEDS_COMMANDS
    await run_module(bot, "enable", "feeds")
    assert server.commands == all_commands(bot)


async def test_command_of_a_disabled_module_is_refused(bot, server) -> None:
    """Discord apps may still show a command for a while after it was removed."""
    await bot.setup_hook()
    command = bot.tree.get_command("cve")
    interaction = MagicMock(guild_id=GUILD_ID, command=command)
    assert await bot.tree.interaction_check(interaction)
    await run_module(bot, "disable", "feeds")
    with pytest.raises(ModuleDisabledError, match="feeds"):
        await bot.tree.interaction_check(interaction)


@pytest.mark.parametrize(
    "error",
    [
        discord.DiscordServerError(MagicMock(status=503, reason="down"), "down"),
        TimeoutError(),
    ],
)
async def test_failed_sync_keeps_the_state_and_can_be_retried(bot, server, error) -> None:
    await bot.setup_hook()
    server.error = error
    reply = await run_module(bot, "disable", "feeds")
    assert "retry" in reply.description
    assert server.commands == all_commands(bot)
    stored = ModuleRegistry(bot.db)
    await stored.load()
    assert not stored.is_enabled("feeds")
    titles = [call.kwargs["title"] for call in bot.modlog.send.await_args_list]
    assert titles == ["Unhandled error", "Module `feeds` disabled"]

    server.error = None
    await run_module(bot, "disable", "feeds")
    assert all_commands(bot) - server.commands == FEEDS_COMMANDS


async def test_slow_sync_does_not_overwrite_a_newer_one(bot, server) -> None:
    await bot.setup_hook()
    server.delays = [0.2, 0]
    await asyncio.gather(run_module(bot, "disable", "feeds"), run_module(bot, "disable", "events"))
    assert all_commands(bot) - server.commands == FEEDS_COMMANDS | {"event"}


async def test_two_admins_toggle_the_same_new_module(bot, server) -> None:
    await bot.setup_hook()
    await asyncio.gather(run_module(bot, "disable", "feeds"), run_module(bot, "enable", "feeds"))
    stored = ModuleRegistry(bot.db)
    await stored.load()
    assert stored.is_enabled("feeds") == bot.modules.is_enabled("feeds")
    assert FEEDS_COMMANDS.issubset(server.commands) == bot.modules.is_enabled("feeds")
