"""Entry point: ``python -m bot.main``."""

from __future__ import annotations

import asyncio
import logging
import sys

from pydantic import ValidationError

from bot.config import BotConfig, ConfigError, Settings, describe_validation_error, load_bot_config
from bot.core.bot import PuszekBot
from bot.core.logging import setup_logging

log = logging.getLogger("bot")


async def _run(bot: PuszekBot, token: str) -> None:
    async with bot:
        await bot.start(token)


def load_configuration() -> tuple[Settings, BotConfig] | None:
    """Load ``.env`` and ``config.yaml`` and set up logging. Reports errors and returns
    ``None`` when one of them is invalid."""
    try:
        settings = Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        print(f"Invalid environment settings: {describe_validation_error(exc)}", file=sys.stderr)
        return None

    setup_logging(settings.log_level, secrets=settings.secret_values())

    try:
        config = load_bot_config(settings.config_path)
    except ConfigError as exc:
        log.error("%s", exc)
        return None
    except ValidationError as exc:
        log.error("Invalid %s: %s", settings.config_path, describe_validation_error(exc))
        return None
    return settings, config


def main() -> int:
    loaded = load_configuration()
    if loaded is None:
        return 2
    settings, config = loaded
    bot = PuszekBot(settings, config)
    try:
        asyncio.run(_run(bot, settings.discord_token.get_secret_value()))
    except KeyboardInterrupt:
        log.info("Shutting down")
    return 0


if __name__ == "__main__":
    sys.exit(main())
