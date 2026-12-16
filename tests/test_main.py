from __future__ import annotations

import importlib
import logging
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from bot.config import BotConfig, Settings
from bot.core.logging import REDACTED, SecretRedactingFilter, setup_logging


def test_import_main_without_token() -> None:
    sys.modules.pop("bot.main", None)
    module = importlib.import_module("bot.main")
    assert callable(module.main)


def test_main_exits_without_token(capsys: pytest.CaptureFixture[str]) -> None:
    from bot.main import main

    assert main() == 2
    assert "discord_token" in capsys.readouterr().err


def test_main_error_does_not_echo_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from bot.main import main

    monkeypatch.setenv("DISCORD_TOKEN", "super-secret-token-value")
    monkeypatch.setenv("GUILD_ID", "not-a-number")
    assert main() == 2
    captured = capsys.readouterr()
    assert "super-secret-token-value" not in captured.err + captured.out


def test_check_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from bot.tools import check_config

    monkeypatch.setattr("bot.main.setup_logging", lambda *args, **kwargs: None)
    monkeypatch.setenv("DISCORD_TOKEN", "x")
    monkeypatch.setenv("GUILD_ID", "1")
    config = tmp_path / "config.yaml"
    config.write_text("channels: {}\n", encoding="utf-8")
    assert check_config.main() == 0
    config.write_text("tickets: {}\n", encoding="utf-8")
    assert check_config.main() == 2
    assert "tickets" in caplog.text


def test_container_checks_the_config_before_migrating() -> None:
    dockerfile = (Path(__file__).parent.parent / "Dockerfile").read_text(encoding="utf-8")
    command = dockerfile[dockerfile.index("CMD [") :]
    assert command.index("bot.tools.check_config && ") < command.index("alembic upgrade")


@pytest.fixture
def bot(tmp_path):
    from bot.core.bot import PuszekBot

    settings = Settings(
        _env_file=None,
        discord_token="x",
        guild_id=42,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
    )
    return PuszekBot(settings, BotConfig())


def test_intents_are_minimal(bot) -> None:
    expected = discord.Intents.none()
    expected.guilds = True
    expected.members = True
    expected.guild_messages = True
    expected.message_content = True
    expected.webhooks = True
    expected.integrations = True
    expected.moderation = True
    assert bot.intents == expected


def test_allowed_mentions(bot) -> None:
    mentions = bot.allowed_mentions
    assert mentions.everyone is False
    assert mentions.roles is False
    assert mentions.users is True


async def test_cogs_autoload(bot) -> None:
    await bot.load_cogs()
    assert "System" in bot.cogs
    await bot.engine.dispose()


async def test_leaves_foreign_guild(bot) -> None:
    foreign = MagicMock(spec=discord.Guild, id=7, leave=AsyncMock())
    foreign.name = "other"
    home = MagicMock(spec=discord.Guild, id=42, leave=AsyncMock())

    assert await bot.leave_if_foreign(foreign) is True
    foreign.leave.assert_awaited_once()
    assert await bot.leave_if_foreign(home) is False
    home.leave.assert_not_awaited()
    await bot.engine.dispose()


def test_log_filter_redacts_secret() -> None:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "token=%s", ("abc123",), None)
    SecretRedactingFilter(["abc123"]).filter(record)
    assert record.getMessage() == f"token={REDACTED}"


async def test_messages_that_mention_the_bot_are_not_parsed_as_commands(bot) -> None:
    bot.process_commands = AsyncMock()
    await bot.on_message(MagicMock())
    bot.process_commands.assert_not_awaited()


async def test_database_errors_do_not_quote_values(bot) -> None:
    with pytest.raises(OperationalError) as info:
        async with bot.db() as session:
            await session.execute(text("SELECT :value FROM missing"), {"value": "private text"})
    assert "private text" not in str(info.value)


def test_debug_logging_leaves_out_sql_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    level = logging.getLogger().level
    try:
        setup_logging("DEBUG")
        assert not logging.getLogger("aiosqlite").isEnabledFor(logging.DEBUG)
        assert not logging.getLogger("discord.http").isEnabledFor(logging.DEBUG)
    finally:
        logging.getLogger().setLevel(level)
