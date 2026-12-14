"""The generated parts of the documentation site."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from bot.core.settings import SPECS
from tools import mkdocs_hooks as hooks

DOCS = Path(__file__).parent.parent / "docs"


@pytest.fixture(scope="module")
def commands():
    return hooks.load_commands()


def test_levels_are_read_from_the_checks(commands) -> None:
    levels = {
        c.qualified_name: hooks.command_level(c) for group in commands.values() for c in group
    }
    assert levels["ping"] == "everyone"
    assert levels["ban"] == "moderator"
    assert levels["announce"] == "admin"
    assert levels["backup restore"] == "server owner"


def test_command_lists_options_and_limits(commands) -> None:
    ban = next(c for c in commands["moderation"] if c.qualified_name == "ban")
    text = hooks.render_command(ban)
    assert "/ban user reason [duration] [delete_message_days]" in text
    assert "| `delete_message_days` | number | no |" in text
    assert "0 to 7" in text


def test_every_module_has_a_page(commands) -> None:
    pages = {path.stem for path in (DOCS / "modules").glob("*.md")} - {"index"}
    assert pages == set(commands) - {"system"} | {"logging", "starboard"}


def test_settings_table_is_complete() -> None:
    text = hooks.render_settings()
    assert all(f"`{key}`" in text for key in SPECS)


def test_every_placeholder_has_a_generator() -> None:
    used = {
        name
        for page in DOCS.rglob("*.md")
        for name in re.findall(r"<!-- generated: ([a-z-]+) -->", page.read_text("utf-8"))
    }
    assert used == set(hooks.GENERATORS)


def test_links_out_of_docs_go_to_github() -> None:
    text = "[a](../../SECURITY.md#x) [b](../commands.md)"
    linked = hooks.link_repository_files(text, "modules/tickets.md", "https://example.com/blob")
    assert linked == "[a](https://example.com/blob/SECURITY.md#x) [b](../commands.md)"


def test_example_config_is_valid_yaml() -> None:
    example = hooks.render_config_example().removeprefix("```yaml\n").removesuffix("\n```")
    assert "channels" in yaml.safe_load(example)
