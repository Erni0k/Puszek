"""Create the log channels and roles that config.yaml does not point to yet.

Usage::

    python -m bot.tools.bootstrap            # dry run: only shows what would be done
    python -m bot.tools.bootstrap --apply    # creates what is missing

For each log channel (``channels.*_log``, ``channels.bot_errors``, ``channels.alerts``) and
role (``roles.board``, ``roles.moderators``, ``roles.member``, ``roles.newcomer``):

- the ID in config.yaml exists on the server: nothing to do;
- a channel or role with the default name exists: its ID is reused;
- otherwise it is created. Log channels go into a category that only the bot and the staff
  roles can see. New roles have no permissions.

It never edits or deletes anything. At the end it prints the IDs to put in config.yaml.
Channels set at runtime with ``/config set`` are not read; this looks at config.yaml only.
"""

from __future__ import annotations

import argparse
import asyncio
import enum
import sys
from collections.abc import Iterable
from dataclasses import dataclass, replace

import discord
from pydantic import ValidationError

from bot.config import (
    BotConfig,
    ConfigError,
    Settings,
    describe_validation_error,
    load_bot_config,
)

LOG_CATEGORY = "puszek-logs"
AUDIT_REASON = "Puszek bootstrap"

# Config key under ``channels`` -> default channel name
LOG_CHANNELS = {
    "mod_log": "mod-log",
    "message_log": "message-log",
    "member_log": "member-log",
    "server_log": "server-log",
    "bot_errors": "bot-errors",
    "alerts": "alerts",
}
# Config key under ``roles`` -> default role name
ROLES = {
    "board": "Board",
    "moderators": "Moderators",
    "member": "Member",
    "newcomer": "Newcomer",
}
STAFF_ROLES = ("board", "moderators")


class Action(enum.StrEnum):
    KEEP = "keep"  # the configured ID exists
    REUSE = "reuse"  # not configured, but one with the default name exists
    CREATE = "create"


@dataclass(frozen=True, slots=True)
class Step:
    kind: str  # "channels" or "roles"
    key: str
    name: str
    action: Action
    id: int | None = None  # known for KEEP and REUSE, set after CREATE

    @property
    def config_key(self) -> str:
        return f"{self.kind}.{self.key}"


@dataclass(frozen=True, slots=True)
class GuildLayout:
    """IDs and names of the server's text channels and roles."""

    channels: dict[int, str]
    roles: dict[int, str]


def _configured_ids(value: int | list[int] | None) -> list[int]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _step(kind: str, key: str, name: str, configured: list[int], existing: dict[int, str]) -> Step:
    for item_id in configured:
        if item_id in existing:
            return Step(kind, key, existing[item_id], Action.KEEP, item_id)
    by_name = [item_id for item_id, item_name in existing.items() if item_name == name]
    if by_name:
        return Step(kind, key, name, Action.REUSE, min(by_name))
    return Step(kind, key, name, Action.CREATE)


def plan_bootstrap(config: BotConfig, layout: GuildLayout) -> list[Step]:
    """Roles first: the log category needs the staff roles for its permissions."""
    steps = [
        _step("roles", key, name, _configured_ids(getattr(config.roles, key)), layout.roles)
        for key, name in ROLES.items()
    ]
    steps += [
        _step(
            "channels", key, name, _configured_ids(getattr(config.channels, key)), layout.channels
        )
        for key, name in LOG_CHANNELS.items()
    ]
    return steps


def describe(step: Step) -> str:
    noun = "channel #" if step.kind == "channels" else "role @"
    if step.action is Action.KEEP:
        return f"ok      {step.config_key}: {noun}{step.name} ({step.id})"
    if step.action is Action.REUSE:
        return f"reuse   {step.config_key}: existing {noun}{step.name} ({step.id})"
    created = f" ({step.id})" if step.id else ""
    return f"create  {step.config_key}: {noun}{step.name}{created}"


def config_snippet(steps: Iterable[Step]) -> str:
    """YAML lines for config.yaml with the IDs that are not there yet."""
    lines: list[str] = []
    for kind in ("channels", "roles"):
        changed = [s for s in steps if s.kind == kind and s.action is not Action.KEEP and s.id]
        if not changed:
            continue
        lines.append(f"{kind}:")
        for step in changed:
            value = f"[{step.id}]" if step.key in STAFF_ROLES else str(step.id)
            lines.append(f"  {step.key}: {value}")
    return "\n".join(lines)


def log_category_overwrites(
    everyone: discord.Role, bot_member: discord.Member, staff: Iterable[discord.Role]
) -> dict[discord.Role | discord.Member, discord.PermissionOverwrite]:
    overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
        everyone: discord.PermissionOverwrite(view_channel=False),
        bot_member: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            embed_links=True,
            attach_files=True,
            read_message_history=True,
        ),
    }
    for role in staff:
        overwrites[role] = discord.PermissionOverwrite(
            view_channel=True, read_message_history=True, send_messages=False
        )
    return overwrites


async def apply_steps(
    guild: discord.Guild,
    bot_member: discord.Member,
    channels: list[discord.abc.GuildChannel],
    steps: list[Step],
    staff_ids: set[int],
) -> list[Step]:
    """Create what ``steps`` mark as CREATE; returns the steps with the new IDs.

    Roles come before channels in ``steps``, so new staff roles can already see the log
    category when it is created.
    """
    category = discord.utils.get(
        (c for c in channels if isinstance(c, discord.CategoryChannel)), name=LOG_CATEGORY
    )
    # guild.roles is not updated by create_role without a gateway connection.
    roles = {role.id: role for role in guild.roles}
    done: list[Step] = []
    for step in steps:
        if step.action is not Action.CREATE:
            done.append(step)
            continue
        created: discord.Role | discord.TextChannel
        if step.kind == "roles":
            created = await guild.create_role(
                name=step.name, permissions=discord.Permissions.none(), reason=AUDIT_REASON
            )
            roles[created.id] = created
        else:
            if category is None:
                staff = staff_ids | {s.id for s in done if s.key in STAFF_ROLES and s.id}
                category = await guild.create_category(
                    LOG_CATEGORY,
                    overwrites=log_category_overwrites(
                        guild.default_role, bot_member, [roles[i] for i in staff if i in roles]
                    ),
                    reason=AUDIT_REASON,
                )
            created = await guild.create_text_channel(
                step.name, category=category, reason=AUDIT_REASON
            )
        done.append(replace(step, id=created.id))
    return done


async def run(settings: Settings, config: BotConfig, apply: bool) -> None:
    client = discord.Client(intents=discord.Intents.none())
    async with client:
        await client.login(settings.discord_token.get_secret_value())
        if client.user is None:
            raise RuntimeError("login() did not set the bot user")
        guild = await client.fetch_guild(settings.guild_id)
        channels = list(await guild.fetch_channels())
        layout = GuildLayout(
            channels={c.id: c.name for c in channels if isinstance(c, discord.TextChannel)},
            roles={r.id: r.name for r in guild.roles if not r.is_default()},
        )
        steps = plan_bootstrap(config, layout)
        if apply:
            bot_member = await guild.fetch_member(client.user.id)
            staff_ids = {*config.roles.board, *config.roles.moderators}
            steps = await apply_steps(guild, bot_member, channels, steps, staff_ids)

    print(f"Server: {guild.name} ({guild.id})")
    for step in steps:
        print(describe(step))
    snippet = config_snippet(steps)
    if not apply and any(s.action is Action.CREATE for s in steps):
        print("\nDry run: nothing was changed. Run again with --apply to create the items above.")
    if snippet:
        print("\nPut these IDs in config.yaml, then restart the bot:\n")
        print(snippet)
    elif apply:
        print("\nNothing to create.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bot.tools.bootstrap",
        description="Create missing log channels and roles from config.yaml.",
    )
    parser.add_argument("--apply", action="store_true", help="create (default: dry run)")
    args = parser.parse_args(argv)
    try:
        settings = Settings()  # type: ignore[call-arg]
        config = load_bot_config(settings.config_path)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"Invalid settings or config: {describe_validation_error(exc)}", file=sys.stderr)
        return 2
    try:
        asyncio.run(run(settings, config, args.apply))
    except discord.Forbidden:
        print(
            "Missing permissions: the bot needs Manage Roles and Manage Channels. "
            "Run it again after fixing them; anything already created is reused.",
            file=sys.stderr,
        )
        return 1
    except discord.LoginFailure:
        print("DISCORD_TOKEN was rejected by Discord.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
