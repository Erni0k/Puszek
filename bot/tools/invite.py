"""Print the invite link with the permissions from ``bot.core.required_permissions``.

Usage::

    python -m bot.tools.invite CLIENT_ID [--guild-id ID] [--exclude MODULE ...]
                                         [--native-automod]

CLIENT_ID is the Application ID from the Developer Portal (General Information). Needs no
token and makes no network requests.
"""

from __future__ import annotations

import argparse
import sys

from bot.core.required_permissions import (
    CORE,
    NATIVE_AUTOMOD,
    REQUIRED_PERMISSIONS,
    all_features,
    invite_permissions,
    invite_url,
)


def build_parser() -> argparse.ArgumentParser:
    features = sorted(all_features() - {CORE, NATIVE_AUTOMOD})
    parser = argparse.ArgumentParser(
        prog="python -m bot.tools.invite",
        description="Print the bot invite link with the minimal permissions.",
    )
    parser.add_argument("client_id", type=int, help="Application ID from the Developer Portal")
    parser.add_argument("--guild-id", type=int, help="preselect this server in the invite")
    parser.add_argument(
        "--exclude",
        nargs="+",
        default=[],
        choices=features,
        metavar="MODULE",
        help=f"modules you will not use: {', '.join(features)}",
    )
    parser.add_argument(
        "--native-automod",
        action="store_true",
        help="add Manage Server for syncing Discord AutoMod rules (automod.native.enabled)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    optional = [NATIVE_AUTOMOD] if args.native_automod else []
    permissions = invite_permissions(exclude=args.exclude, optional=optional)
    granted = [
        need.permission for need in REQUIRED_PERMISSIONS if getattr(permissions, need.permission)
    ]
    print(f"Permissions ({permissions.value}): {', '.join(granted)}")
    print(invite_url(args.client_id, permissions, args.guild_id))
    return 0


if __name__ == "__main__":
    sys.exit(main())
