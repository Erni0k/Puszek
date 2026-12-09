"""Entry point: ``python -m bot.main``."""

from __future__ import annotations

import asyncio
import logging
import sys

from pydantic import ValidationError

from bot.config import ConfigError, Settings, load_bot_config
from bot.core.bot import PuszekBot
from bot.core.logging import setup_logging

log = logging.getLogger("bot")


def _describe_validation_error(exc: ValidationError) -> str:
    # Only field names and messages; never input values, which may contain secrets.
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}" for err in exc.errors()
    )


async def _run(bot: PuszekBot, token: str) -> None:
    async with bot:
        await bot.start(token)


def main() -> int:
    try:
        settings = Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        print(f"Invalid environment settings: {_describe_validation_error(exc)}", file=sys.stderr)
        return 2

    token = settings.discord_token.get_secret_value()
    secrets = [token]
    for optional in (settings.ticket_hash_salt, settings.nvd_api_key):
        if optional is not None:
            secrets.append(optional.get_secret_value())
    setup_logging(settings.log_level, secrets=secrets)

    try:
        config = load_bot_config(settings.config_path)
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    except ValidationError as exc:
        log.error("Invalid %s: %s", settings.config_path, _describe_validation_error(exc))
        return 2

    bot = PuszekBot(settings, config)
    try:
        asyncio.run(_run(bot, token))
    except KeyboardInterrupt:
        log.info("Shutting down")
    return 0


if __name__ == "__main__":
    sys.exit(main())
