"""End web panel sessions without the panel.

Usage::

    python -m bot.tools.panel_sessions --revoke-all

Deletes every panel session from the database, so everyone has to log in again. It works
while the bot runs: the panel checks the session on every request. Use it after a leak of
``PANEL_CLIENT_SECRET``, the database or a session cookie (docs/DEPLOYMENT.md).
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from pydantic import ValidationError

from bot.cogs.panel.sessions import delete_all_sessions
from bot.config import Settings, describe_validation_error
from bot.db.base import create_engine, create_session_factory


async def revoke_all(database_url: str) -> int:
    engine = create_engine(database_url)
    try:
        return await delete_all_sessions(create_session_factory(engine))
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bot.tools.panel_sessions",
        description="End web panel sessions.",
    )
    parser.add_argument(
        "--revoke-all", action="store_true", required=True, help="end every panel session"
    )
    parser.parse_args(argv)
    try:
        settings = Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        print(f"Invalid settings: {describe_validation_error(exc)}", file=sys.stderr)
        return 2
    count = asyncio.run(revoke_all(settings.database_url))
    print(f"Ended {count} panel session(s). Everyone has to log in again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
