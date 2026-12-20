"""Rules the whole code base must keep. See docs/SECURITY-REVIEW.md."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer
from discord import app_commands

from bot.cogs.panel.server import create_app
from bot.config import BotConfig, PanelConfig, Settings
from bot.core.bot import ALLOWED_MENTIONS, PuszekBot
from bot.core.modules import ModuleRegistry
from bot.core.permissions import staff_checks

BOT_DIR = Path(__file__).parent.parent / "bot"
SOURCES = {path.relative_to(BOT_DIR).as_posix(): path for path in BOT_DIR.rglob("*.py")}

# Commands any member may use. Everything else must have a require_staff check.
PUBLIC_COMMANDS = {
    "ping",
    "status",
    "cve",
    "cve-alerts list",
    "cve-alerts subscribe",
    "cve-alerts unsubscribe",
}


def calls(source: str) -> Iterator[tuple[str, ast.Call]]:
    """Every call in ``source`` as (called name, node)."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            yield ast.unparse(node.func), node


@pytest.fixture
async def commands(tmp_path) -> list[app_commands.Command]:
    settings = Settings(
        _env_file=None,
        discord_token="x",
        guild_id=42,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
    )
    bot = PuszekBot(settings, BotConfig())
    await bot.load_cogs()
    found = [c for c in bot.tree.walk_commands() if isinstance(c, app_commands.Command)]
    for name in list(bot.cogs):
        await bot.remove_cog(name)
    await bot.engine.dispose()
    return found


async def test_only_listed_commands_are_public(commands) -> None:
    public = {c.qualified_name for c in commands if not staff_checks(c)}
    assert public == PUBLIC_COMMANDS
    assert len(commands) > len(public)


async def test_text_options_have_a_length_limit(commands) -> None:
    unlimited = {
        f"{command.qualified_name} {parameter.name}"
        for command in commands
        for parameter in command.parameters
        if parameter.type.name == "string"
        and not parameter.choices
        and (parameter.max_value or 10_000) > 4000
    }
    assert unlimited == set()


def test_mentions_are_off_by_default() -> None:
    assert ALLOWED_MENTIONS.everyone is False
    assert ALLOWED_MENTIONS.roles is False


# Panel routes anyone may call. Everything else needs a logged-in session.
PUBLIC_PANEL_ROUTES = {"/api/health"}
PANEL_ORIGIN = "https://panel.example.ts.net"
# Routes that must be in the test, so a route module that stops registering is noticed.
EXPECTED_PANEL_ROUTES = {
    ("GET", "/api/settings"),
    ("PUT", "/api/settings/{key}"),
    ("DELETE", "/api/settings/{key}"),
    ("GET", "/api/guild/channels"),
    ("GET", "/api/guild/roles"),
    ("GET", "/api/modules"),
    ("PUT", "/api/modules/{name}"),
    ("GET", "/api/cases"),
    ("GET", "/api/cases/{case_id}"),
    ("PATCH", "/api/cases/{case_id}/reason"),
    ("GET", "/api/members"),
    ("GET", "/api/logs"),
    ("GET", "/api/stats"),
    ("GET", "/api/events"),
    ("POST", "/api/events"),
    ("DELETE", "/api/events/{event_id}"),
    ("GET", "/api/events/{event_id}/attendance"),
    ("GET", "/api/announcements"),
    ("POST", "/api/announcements"),
    ("DELETE", "/api/announcements/{announcement_id}"),
}


async def test_panel_routes_need_a_login() -> None:
    config = BotConfig(panel=PanelConfig(enabled=True, public_url=PANEL_ORIGIN))
    bot = SimpleNamespace(config=config, db=None, modules=ModuleRegistry(None))
    app = create_app(bot)  # type: ignore[arg-type]
    routes = [
        (route.method, route.resource.canonical)
        for route in app.router.routes()
        if route.resource is not None and route.method != "HEAD"
    ]
    protected = [
        (method, path)
        for method, path in routes
        if path not in PUBLIC_PANEL_ROUTES and not path.startswith("/auth/")
    ]
    assert len(protected) >= 2
    assert EXPECTED_PANEL_ROUTES <= set(protected)
    client = TestClient(TestServer(app), cookie_jar=aiohttp.DummyCookieJar())
    await client.start_server()
    try:
        for method, path in protected:
            headers = {"Origin": PANEL_ORIGIN, "Content-Type": "application/json"}
            # A sample value for each placeholder, e.g. /api/cases/{case_id} -> /api/cases/1
            url = re.sub(r"\{[^}]+\}", "1", path)
            response = await client.request(method, url, headers=headers, data="{}")
            assert response.status == 401, f"{method} {path}"
    finally:
        await client.close()


@pytest.mark.parametrize("name", sorted(SOURCES))
def test_source_rules(name: str) -> None:
    source = SOURCES[name].read_text(encoding="utf-8")
    for called, call in calls(source):
        assert called not in {"eval", "exec", "compile", "os.system"}, f"{name}:{call.lineno}"
        assert not called.startswith(("subprocess.", "pickle.")), f"{name}:{call.lineno}"
        # The shared HTTP client is the only way out; it checks the domain allowlist.
        if called.endswith("ClientSession"):
            assert name == "core/http.py"
        # SQL text must be a constant: values go through the ORM.
        if called in {"text", "sa.text", "sqlalchemy.text"} or called.endswith("exec_driver_sql"):
            assert isinstance(call.args[0], ast.Constant), f"{name}:{call.lineno}"
        if called.endswith("AllowedMentions"):
            everyone = next((k.value for k in call.keywords if k.arg == "everyone"), None)
            assert isinstance(everyone, ast.Constant), f"{name}:{call.lineno}"
            assert everyone.value is False, f"{name}:{call.lineno}"
    for node in ast.walk(ast.parse(source)):
        # The base classes check the guild, the module state and the rate limit.
        if isinstance(node, ast.ClassDef) and name != "core/cooldowns.py":
            bases = {ast.unparse(base) for base in node.bases}
            unchecked = {"discord.ui.View", "discord.ui.LayoutView", "discord.ui.Modal"}
            assert not bases & unchecked, f"{name}:{node.lineno}"
    assert not re.search(r"AllowedMentions\.all\(", source)
