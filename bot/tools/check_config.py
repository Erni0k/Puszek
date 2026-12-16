"""Check ``.env`` and ``config.yaml`` without starting the bot.

Usage::

    python -m bot.tools.check_config

The container runs it before the database migrations, so a configuration that the new
version rejects stops the update before any data changes.
"""

from __future__ import annotations

import sys

from bot.main import load_configuration


def main() -> int:
    return 2 if load_configuration() is None else 0


if __name__ == "__main__":
    sys.exit(main())
