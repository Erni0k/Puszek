"""Error types and the global interaction error handler.

The user gets a short ephemeral message. Unexpected errors are logged with an error ID
and reported to the ``bot_errors`` channel with the exception type and stack frames only:
no exception message, command arguments, user names or IDs, and known secrets redacted.
"""

from __future__ import annotations

import enum
import logging
import traceback
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands

from bot.core.logging import redact

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

GENERIC_MESSAGE = "Something went wrong. The error was reported (ID: `{error_id}`)."


class UserFacingError(app_commands.AppCommandError):
    """An expected error whose message is safe to show to the user as is."""


class InvalidInputError(UserFacingError, ValueError):
    """Invalid user input. Also a :class:`ValueError`, so pure helpers can raise it and
    callers that parse untrusted data can catch it as one."""


class NotAllowedError(UserFacingError):
    """The actor may not do this to the target, e.g. a case about someone above them."""


class ModuleDisabledError(UserFacingError):
    def __init__(self, module: str | None) -> None:
        super().__init__(f"The {module or 'requested'} module is disabled.")
        self.module = module


class MissingStaffLevelError(app_commands.CheckFailure):
    def __init__(self, level: enum.IntEnum) -> None:
        super().__init__(f"Requires staff level {level.name}")
        self.level = level


class CooldownActiveError(app_commands.CheckFailure):
    def __init__(self, retry_after: float) -> None:
        super().__init__(f"On cooldown for {retry_after:.1f}s")
        self.retry_after = retry_after


def unwrap(error: BaseException) -> BaseException:
    if isinstance(error, app_commands.CommandInvokeError):
        return error.original
    return error


def user_message(error: BaseException) -> str | None:
    """The message for an expected error, or ``None`` if the error is unexpected."""
    if isinstance(error, UserFacingError):
        return str(error)
    if isinstance(error, MissingStaffLevelError):
        return f"You need the {error.level.name.lower()} staff level to use this."
    if isinstance(error, CooldownActiveError | app_commands.CommandOnCooldown):
        seconds = max(1, round(error.retry_after))
        return f"You are doing that too fast. Try again in {seconds}s."
    if isinstance(error, app_commands.TransformerError):
        return "One of the options has an invalid value."
    if isinstance(error, app_commands.NoPrivateMessage):
        return "This can only be used on the server."
    if isinstance(error, app_commands.BotMissingPermissions):
        return "The bot is missing permissions for this."
    if isinstance(error, app_commands.CheckFailure):
        return "You cannot use this here."
    return None


def _short_path(filename: str) -> str:
    """Trim a path to its package part so local paths (and user names) are not shown."""
    parts = Path(filename).parts
    for anchor in ("bot", "discord", "site-packages"):
        if anchor in parts:
            index = len(parts) - 1 - parts[::-1].index(anchor)
            return "/".join(parts[index + (anchor == "site-packages") :])
    return parts[-1] if parts else filename


def format_frames(error: BaseException, limit: int = 1000) -> str:
    """Exception type and stack frames (file, line, function) only.

    No exception message and no source lines, which could echo user input.
    """
    frames = [
        f"{_short_path(frame.filename)}:{frame.lineno} in {frame.name}"
        for frame in traceback.extract_tb(error.__traceback__)
    ]
    frames.append(f"{type(error).__module__}.{type(error).__qualname__}")
    text = "\n".join(frames)
    return text if len(text) <= limit else "..." + text[-(limit - 3) :]


async def respond(interaction: discord.Interaction[Any], message: str) -> None:
    """Send an ephemeral message, whether or not the interaction was answered."""
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        log.debug("Could not send error message to the user")


async def report_error(bot: PuszekBot, error: BaseException, where: str) -> str:
    """Log an unexpected error and post it to the bot_errors channel. Returns the ID."""
    error_id = uuid.uuid4().hex[:8]
    log.error("Unhandled error %s in %s", error_id, where, exc_info=error)

    from bot.core.modlog import LogChannel
    from bot.utils.embeds import Colour, Trusted

    frames = redact(format_frames(error), bot.secrets)
    await bot.modlog.send(
        LogChannel.BOT_ERRORS,
        title="Unhandled error",
        colour=Colour.ERROR,
        fields=[
            ("Error ID", Trusted(f"`{error_id}`"), True),
            ("Where", where, True),
            ("Traceback", Trusted(f"```py\n{frames.replace('```', "'''")}\n```"), False),
        ],
    )
    return error_id


def describe_interaction(interaction: discord.Interaction[Any]) -> str:
    command = interaction.command
    if command is not None:
        return f"/{command.qualified_name}"
    if interaction.type is discord.InteractionType.component:
        return "component"
    if interaction.type is discord.InteractionType.modal_submit:
        return "modal"
    return "interaction"


async def handle_interaction_error(
    interaction: discord.Interaction[Any], error: BaseException
) -> None:
    error = unwrap(error)
    message = user_message(error)
    if message is None:
        bot: PuszekBot = interaction.client  # type: ignore[assignment]
        try:
            error_id = await report_error(bot, error, describe_interaction(interaction))
        except Exception:
            log.exception("Failed to report an error")
            error_id = "n/a"
        message = GENERIC_MESSAGE.format(error_id=error_id)
    else:
        log.debug("Expected error in %s: %s", describe_interaction(interaction), type(error))
    await respond(interaction, message)
