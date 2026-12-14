"""MkDocs hooks: fill the reference pages from the code and link repository files to GitHub.

A page asks for generated content with a line such as ``<!-- generated: commands -->``.
"""

from __future__ import annotations

import asyncio
import posixpath
import re
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from discord import app_commands

from bot.config import BotConfig, Settings
from bot.core.bot import PuszekBot
from bot.core.permissions import StaffLevel, staff_checks
from bot.core.required_permissions import CORE, REQUIRED_PERMISSIONS
from bot.core.settings import SPECS

if TYPE_CHECKING:
    from mkdocs.config.defaults import MkDocsConfig
    from mkdocs.structure.files import Files
    from mkdocs.structure.pages import Page

ROOT = Path(__file__).resolve().parents[1]
LEVELS = {
    StaffLevel.NONE: "everyone",
    StaffLevel.MODERATOR: "moderator",
    StaffLevel.ADMIN: "admin",
}
# /backup restore checks the server owner in the command itself, after the admin check.
OWNER_COMMANDS = frozenset({"backup restore"})
TYPE_NAMES = {"string": "text", "integer": "number", "boolean": "true or false", "user": "member"}
NO_DESCRIPTION = "…"  # what discord.py uses when an option has no description

_PLACEHOLDER = re.compile(r"^<!-- generated: ([a-z-]+) -->$", re.MULTILINE)
_RELATIVE_LINK = re.compile(r"\]\((\.\./[^)#\s]+)(#[^)\s]*)?\)")


def load_commands() -> dict[str, list[app_commands.Command[Any, ..., Any]]]:
    """Slash commands by module, read from the cogs without connecting to Discord."""
    return asyncio.run(_load_commands())


async def _load_commands() -> dict[str, list[app_commands.Command[Any, ..., Any]]]:
    settings = Settings(
        _env_file=None,
        discord_token="unused",  # noqa: S106
        guild_id=1,
        database_url="sqlite+aiosqlite:///:memory:",
    )
    bot = PuszekBot(settings, BotConfig())
    await bot.load_cogs()
    modules: defaultdict[str, list[app_commands.Command[Any, ..., Any]]] = defaultdict(list)
    for command in bot.tree.walk_commands():
        if isinstance(command, app_commands.Command):
            modules[command.module.split(".")[2]].append(command)
    for name in list(bot.cogs):
        await bot.remove_cog(name)
    await bot.engine.dispose()
    return {
        module: sorted(modules[module], key=lambda command: command.qualified_name)
        for module in sorted(modules)
    }


def command_level(command: app_commands.Command[Any, ..., Any]) -> str:
    if command.qualified_name in OWNER_COMMANDS:
        return "server owner"
    return LEVELS[max((check.level for check in staff_checks(command)), default=StaffLevel.NONE)]


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _limits(option: app_commands.Parameter) -> str:
    if option.choices:
        return ", ".join(f"`{choice.name}`" for choice in option.choices)
    low, high = option.min_value, option.max_value
    unit = " characters" if option.type.name == "string" else ""
    if low is not None and high is not None:
        return f"{low} to {high}{unit}"
    if low is not None:
        return f"at least {low}{unit}"
    return ""


def render_command(command: app_commands.Command[Any, ..., Any]) -> str:
    usage = [f"/{command.qualified_name}"]
    rows = []
    for option in command.parameters:
        name = option.display_name
        usage.append(name if option.required else f"[{name}]")
        description = str(option.description)
        rows.append(
            [
                f"`{name}`",
                TYPE_NAMES.get(option.type.name, option.type.name),
                "yes" if option.required else "no",
                "" if description == NO_DESCRIPTION else _cell(description),
                _limits(option),
            ]
        )
    parts = [
        f"### /{command.qualified_name}",
        f"{command.description.rstrip('.')}. Level: **{command_level(command)}**.",
        f"```text\n{' '.join(usage)}\n```",
    ]
    if rows:
        parts.append(_table(["Option", "Type", "Required", "Description", "Limits"], rows))
    return "\n\n".join(parts)


def render_commands() -> str:
    parts = []
    for module, commands in load_commands().items():
        parts.append(f"## {module}")
        parts.extend(render_command(command) for command in commands)
    return "\n\n".join(parts)


def render_command_index() -> str:
    rows = [
        [
            f"[`/{command.qualified_name}`](#{command.qualified_name.replace(' ', '-')})",
            command_level(command),
            module,
            _cell(command.description.rstrip(".")),
        ]
        for module, commands in load_commands().items()
        for command in commands
    ]
    return _table(["Command", "Level", "Module", "What it does"], rows)


def render_settings() -> str:
    config = BotConfig()
    rows = []
    for spec in SPECS.values():
        default = spec.default(config)
        rows.append(
            [
                f"`{spec.key}`",
                spec.type.value,
                "not set" if default is None else f"`{_cell(default)}`",
            ]
        )
    return _table(["Setting", "Type", "Default"], rows)


def render_permissions() -> str:
    rows = [
        [
            need.permission.replace("_", " ").title(),
            "all modules" if CORE in need.features else ", ".join(f"`{f}`" for f in need.features),
        ]
        for need in REQUIRED_PERMISSIONS
    ]
    return _table(["Permission", "Needed by"], rows)


def render_config_example() -> str:
    text = (ROOT / "config.example.yaml").read_text(encoding="utf-8")
    return f"```yaml\n{text.rstrip()}\n```"


GENERATORS: dict[str, Callable[[], str]] = {
    "commands": render_commands,
    "command-index": render_command_index,
    "settings": render_settings,
    "permissions": render_permissions,
    "config-example": render_config_example,
}


def link_repository_files(markdown: str, page_path: str, blob_url: str) -> str:
    """Point links that leave ``docs/`` at GitHub, so they work there and on the site."""

    def replace(match: re.Match[str]) -> str:
        path = posixpath.normpath(
            posixpath.join("docs", posixpath.dirname(page_path), match.group(1))
        )
        if path.startswith("docs/"):
            return match.group(0)
        return f"]({blob_url}/{path}{match.group(2) or ''})"

    return _RELATIVE_LINK.sub(replace, markdown)


def on_page_markdown(markdown: str, *, page: Page, config: MkDocsConfig, files: Files) -> str:
    markdown = _PLACEHOLDER.sub(lambda match: GENERATORS[match.group(1)](), markdown)
    return link_repository_files(markdown, page.file.src_uri, f"{config.repo_url}/blob/main")
