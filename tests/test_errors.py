from __future__ import annotations

import io
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from bot.core.errors import (
    CooldownActiveError,
    MissingStaffLevelError,
    UserFacingError,
    format_frames,
    handle_interaction_error,
    user_message,
)
from bot.core.modlog import LogChannel, ModLog
from bot.core.permissions import StaffLevel
from bot.utils.embeds import (
    DESCRIPTION_LIMIT,
    Trusted,
    escape_user_text,
    make_embed,
    truncate,
)

TOKEN = "super-secret-token"


def test_user_messages_for_expected_errors() -> None:
    assert user_message(UserFacingError("Nope.")) == "Nope."
    assert "admin" in user_message(MissingStaffLevelError(StaffLevel.ADMIN))
    assert "3s" in user_message(CooldownActiveError(2.6))
    assert user_message(app_commands.CheckFailure()) is not None
    assert user_message(RuntimeError("boom")) is None


def raise_with_secret() -> None:
    raise ValueError(f"user said hello, token {TOKEN}")


def test_format_frames_has_no_exception_message() -> None:
    try:
        raise_with_secret()
    except ValueError as exc:
        text = format_frames(exc)
    assert "raise_with_secret" in text
    assert "builtins.ValueError" in text
    assert "user said hello" not in text


def make_interaction(*, done: bool = False) -> MagicMock:
    interaction = MagicMock()
    interaction.response.is_done.return_value = done
    interaction.response.send_message = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.command.qualified_name = "config set"
    bot = interaction.client
    bot.secrets = [TOKEN]
    bot.modlog.send = AsyncMock()
    return interaction


async def test_expected_error_is_ephemeral_and_not_reported() -> None:
    interaction = make_interaction()
    error = app_commands.CommandInvokeError(MagicMock(), UserFacingError("Bad value."))
    await handle_interaction_error(interaction, error)
    interaction.response.send_message.assert_awaited_once_with("Bad value.", ephemeral=True)
    interaction.client.modlog.send.assert_not_awaited()


async def test_unexpected_error_reported_without_details(caplog) -> None:
    interaction = make_interaction(done=True)
    try:
        raise_with_secret()
    except ValueError as exc:
        error = exc
    await handle_interaction_error(interaction, error)

    (message,), kwargs = interaction.followup.send.await_args
    assert kwargs["ephemeral"] is True
    assert "error was reported" in message
    assert TOKEN not in message and "hello" not in message

    report = interaction.client.modlog.send.await_args
    assert report.args[0] is LogChannel.BOT_ERRORS
    reported = " ".join(str(v) for f in report.kwargs["fields"] for v in f)
    assert "/config set" in reported
    assert "user said hello" not in reported
    assert TOKEN not in reported
    assert any(r.levelname == "ERROR" for r in caplog.records)


async def test_failed_reply_does_not_raise() -> None:
    interaction = make_interaction()
    interaction.response.send_message.side_effect = discord.HTTPException(
        MagicMock(status=404), "gone"
    )
    await handle_interaction_error(interaction, UserFacingError("x"))


@pytest.mark.parametrize(
    ("raw", "forbidden"),
    [
        ("@everyone hi", "@everyone"),
        ("@here", "@here"),
        ("<@123456789012345678>", "<@1"),
        ("<@&123456789012345678>", "<@&"),
        ("<#123456789012345678>", "<#"),
        ("**bold**", "**bold**"),
        ("`code`", "`code`"),
    ],
)
def test_escape_user_text(raw: str, forbidden: str) -> None:
    assert forbidden not in escape_user_text(raw)


def test_make_embed_escapes_untrusted_but_not_trusted() -> None:
    embed = make_embed("@everyone", "**x** <@1>", fields=[("f", Trusted("<#5>"))])
    assert "@everyone" not in embed.title
    assert "**x**" not in embed.description
    assert embed.fields[0].value == "<#5>"


def test_embed_limits() -> None:
    embed = make_embed("t", "x" * 10_000, fields=[("n", "v" * 5000)] * 30)
    assert len(embed.description) == DESCRIPTION_LIMIT
    assert len(embed.fields) == 25
    assert len(embed.fields[0].value) == 1024
    assert truncate("abc", 2) == "a…"


def make_modlog(channel) -> ModLog:
    bot = MagicMock()
    bot.home_guild_id = 42
    bot.settings_store.get.return_value = 555
    bot.get_channel.return_value = channel
    return ModLog(bot)


def make_text_channel(guild_id: int = 42) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild.id = guild_id
    channel.send = AsyncMock()
    return channel


async def test_modlog_sends_escaped_embed_without_mentions() -> None:
    channel = make_text_channel()
    modlog = make_modlog(channel)
    await modlog.send(LogChannel.MESSAGE, title="Message deleted", description="@everyone **hi**")
    modlog.bot.settings_store.get.assert_called_with("channels.message_log")
    kwargs = channel.send.await_args.kwargs
    assert "@everyone" not in kwargs["embed"].description
    assert kwargs["allowed_mentions"].everyone is False
    assert kwargs["allowed_mentions"].users is False
    assert kwargs["allowed_mentions"].roles is False


async def test_modlog_attaches_file() -> None:
    channel = make_text_channel()
    file = discord.File(io.BytesIO(b"text"), filename="log.txt")
    await make_modlog(channel).send(LogChannel.MESSAGE, title="Bulk delete", file=file)
    assert channel.send.await_args.kwargs["file"] is file


async def test_modlog_skips_unset_or_foreign_channel() -> None:
    modlog = make_modlog(make_text_channel())
    modlog.bot.settings_store.get.return_value = None
    assert await modlog.send(LogChannel.MOD, title="x") is None

    foreign = make_text_channel(guild_id=7)
    assert await make_modlog(foreign).send(LogChannel.MOD, title="x") is None
    foreign.send.assert_not_awaited()


async def test_modlog_swallows_http_errors() -> None:
    channel = make_text_channel()
    channel.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    assert await make_modlog(channel).send(LogChannel.SERVER, title="x") is None


async def test_error_posts_are_limited() -> None:
    channel = make_text_channel()
    modlog = make_modlog(channel)
    for _ in range(30):
        await modlog.send(LogChannel.BOT_ERRORS, title="Unhandled error")
    assert channel.send.await_count == 10
    await modlog.send(LogChannel.MOD, title="Case")
    assert channel.send.await_count == 11
