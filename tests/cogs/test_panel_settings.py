from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import select

from bot.cogs.panel.models import PanelAudit
from bot.cogs.panel.routes_settings import AUDIT_TEXT_LIMIT, SYNC_FAILED
from bot.config import BotConfig
from bot.core.settings import SettingsStore
from tests.cogs.test_panel import (
    ADMIN_ID,
    BOARD_ROLE,
    MOD_ID,
    MOD_ROLE,
    FakeBot,
    FakeGuild,
    csrf_for,
    log_in,
    make_client,
    panel_config,
    unsafe_headers,
)
from tests.cogs.test_panel import (
    db as db,  # fixture
)

CHANNEL_ID = 123456789012345678
MUTED_CHANNEL_ID = 123456789012345679
ROLE_ID = 223456789012345678
HIGH_ROLE_ID = 223456789012345679
STAFF_ROLE_ID = 223456789012345680
EVERYONE_ID = 323456789012345678


class FakeRole:
    def __init__(self, role_id: int, name: str, position: int, **extra: object) -> None:
        self.id = role_id
        self.name = name
        self.position = position
        self.permissions = discord.Permissions.none()
        self.managed = False
        self.color = discord.Colour(0x3498DB)
        self.__dict__.update(extra)

    def is_default(self) -> bool:
        return self.id == EVERYONE_ID

    def __lt__(self, other: FakeRole) -> bool:
        return self.position < other.position

    def __ge__(self, other: FakeRole) -> bool:
        return self.position >= other.position


def make_channel(guild: FakeGuild, channel_id: int, name: str, *, can_post: bool) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.name = name
    channel.guild = guild
    channel.category = SimpleNamespace(name="Staff")
    channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, send_messages=can_post, embed_links=True
    )
    return channel


class SettingsGuild(FakeGuild):
    def __init__(self) -> None:
        super().__init__()
        self.roles = [
            FakeRole(EVERYONE_ID, "@everyone", 0),
            FakeRole(ROLE_ID, "Member", 5),
            FakeRole(STAFF_ROLE_ID, "Staff", 10),
            FakeRole(BOARD_ROLE, "Board", 20),
            FakeRole(HIGH_ROLE_ID, "High", 30),
        ]
        self.text_channels = [
            make_channel(self, CHANNEL_ID, "mod-log", can_post=True),
            make_channel(self, MUTED_CHANNEL_ID, "read-only", can_post=False),
        ]
        self.me = MagicMock(spec=discord.Member)
        self.me.id = 99
        self.me.top_role = FakeRole(0, "Bot", 50)

    def get_channel(self, channel_id: int) -> MagicMock | None:
        return next((c for c in self.text_channels if c.id == channel_id), None)

    def get_role(self, role_id: int) -> FakeRole | None:
        return next((r for r in self.roles if r.id == role_id), None)


def cog_in(module: str) -> object:
    return type("Cog", (), {"__module__": f"bot.cogs.{module}.cog"})()


class SettingsBot(FakeBot):
    def __init__(self, db) -> None:
        super().__init__(db, panel_config())
        self.config = BotConfig(
            roles={"board": [BOARD_ROLE], "moderators": [MOD_ROLE, STAFF_ROLE_ID]},
            panel=panel_config(),
        )
        old = self.guild
        self.guild = SettingsGuild()
        for user_id, member in old.members.items():
            member.guild = self.guild
            member.top_role = self.guild.get_role(BOARD_ROLE)
            self.guild.members[user_id] = member
        self.settings_store = SettingsStore(db, self.config)
        self.cogs = {
            name: cog_in(name) for name in ("admin", "system", "panel", "moderation", "feeds")
        }
        self.sync_ok = True
        self.set_module_enabled = AsyncMock(side_effect=self._set_module_enabled)

    async def _set_module_enabled(self, module: str, enabled: bool, *, actor_id: int) -> bool:
        await self.modules.set_enabled(module, enabled, actor_id=actor_id)
        return self.sync_ok


@pytest.fixture
def bot(db) -> SettingsBot:
    return SettingsBot(db)


@pytest.fixture
async def client(bot):
    from bot.cogs.panel.server import create_app

    client = await make_client(create_app(bot))  # type: ignore[arg-type]
    yield client
    await client.close()


async def headers_for(client, bot, user_id: int = ADMIN_ID) -> dict[str, str]:
    session = await log_in(client, bot, user_id)
    return unsafe_headers(session, await csrf_for(client, session))


async def put(client, path: str, headers: dict[str, str], body: object):
    return await client.put(path, headers=headers, data=json.dumps(body))


async def audit_rows(db) -> list[PanelAudit]:
    async with db() as session:
        rows = (await session.scalars(select(PanelAudit))).all()
    return [row for row in rows if row.action not in ("login", "logout")]


# Settings


async def test_moderator_reads_every_setting(client, bot) -> None:
    headers = await headers_for(client, bot, MOD_ID)
    response = await client.get("/api/settings", headers=headers)
    assert response.status == 200
    settings = {item["key"]: item for item in (await response.json())["settings"]}
    assert "roles.board" not in settings
    assert settings["thresholds.spam_message_count"]["type"] == "int"
    assert settings["thresholds.spam_message_count"]["section"] == "thresholds"
    assert settings["channels.mod_log"]["nullable"] is True
    assert settings["messages.welcome"]["changed"] is False
    assert settings["messages.welcome"]["value"] == settings["messages.welcome"]["default"]


async def test_moderator_cannot_change(client, bot) -> None:
    headers = await headers_for(client, bot, MOD_ID)
    response = await put(
        client, "/api/settings/thresholds.spam_message_count", headers, {"value": 3, "previous": 5}
    )
    assert response.status == 403
    response = await client.delete(
        "/api/settings/messages.welcome", headers=headers, data=json.dumps({"previous": None})
    )
    assert response.status == 403
    response = await put(client, "/api/modules/feeds", headers, {"enabled": False})
    assert response.status == 403
    assert not bot.settings_store.is_overridden("thresholds.spam_message_count")
    assert bot.modules.is_enabled("feeds")


async def test_change_a_number(client, bot, db) -> None:
    key = "thresholds.spam_message_count"
    before = bot.settings_store.get(key)
    headers = await headers_for(client, bot)
    response = await put(client, f"/api/settings/{key}", headers, {"value": 7, "previous": before})
    assert response.status == 200
    body = await response.json()
    assert body["value"] == 7 and body["changed"] is True
    assert bot.settings_store.get(key) == 7
    [row] = await audit_rows(db)
    assert (row.actor_id, row.action, row.target) == (ADMIN_ID, "settings.update", key)
    assert json.loads(row.before) == {"value": before}
    assert json.loads(row.after) == {"value": 7}
    bot.modlog.send.assert_awaited()


async def test_stale_previous_value_is_a_conflict(client, bot, db) -> None:
    key = "thresholds.spam_message_count"
    headers = await headers_for(client, bot)
    await bot.settings_store.set(key, 9, actor_id=MOD_ID)
    response = await put(client, f"/api/settings/{key}", headers, {"value": 7, "previous": 5})
    assert response.status == 409
    assert bot.settings_store.get(key) == 9
    response = await client.delete(
        f"/api/settings/{key}", headers=headers, data=json.dumps({"previous": 5})
    )
    assert response.status == 409
    assert bot.settings_store.is_overridden(key)
    assert await audit_rows(db) == []


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("thresholds.spam_message_count", 0, "between"),
        ("thresholds.spam_message_count", "7", "of type int"),
        ("thresholds.spam_message_count", None, "cannot be empty"),
        ("messages.welcome", None, "cannot be empty"),
        ("messages.welcome", "x" * 1001, "at most"),
        ("channels.mod_log", str(MUTED_CHANNEL_ID), "Send Messages"),
        ("channels.mod_log", "123", "channel"),
        ("channels.mod_log", 5, "of type channel"),
        ("channels.mod_log", "9" * 5000, "of type channel"),
        ("roles.member", str(STAFF_ROLE_ID), "reserved for staff"),
        ("roles.member", str(HIGH_ROLE_ID), "below"),
        ("roles.member", str(EVERYONE_ID), "@everyone"),
        ("no.such_key", 1, "Unknown setting"),
    ],
)
async def test_invalid_values_are_refused(client, bot, db, key, value, message) -> None:
    headers = await headers_for(client, bot)
    previous = bot.settings_store.get(key) if key != "no.such_key" else None
    if isinstance(previous, int) and key.startswith(("channels.", "roles.")):
        previous = str(previous)
    response = await put(
        client, f"/api/settings/{key}", headers, {"value": value, "previous": previous}
    )
    assert response.status == 400
    assert message in (await response.json())["error"]
    assert await audit_rows(db) == []


async def test_change_channel_and_role(client, bot) -> None:
    headers = await headers_for(client, bot)
    response = await put(
        client,
        "/api/settings/channels.mod_log",
        headers,
        {"value": str(CHANNEL_ID), "previous": None},
    )
    assert response.status == 200
    assert (await response.json())["value"] == str(CHANNEL_ID)
    assert bot.settings_store.get("channels.mod_log") == CHANNEL_ID
    response = await put(
        client, "/api/settings/roles.member", headers, {"value": str(ROLE_ID), "previous": None}
    )
    assert response.status == 200
    response = await put(
        client, "/api/settings/roles.member", headers, {"value": None, "previous": str(ROLE_ID)}
    )
    assert response.status == 200
    assert bot.settings_store.get("roles.member") is None


async def test_long_text_is_cut_in_the_audit_log(client, bot, db) -> None:
    key = "messages.welcome"
    headers = await headers_for(client, bot)
    text = "a" * 900
    response = await put(
        client,
        f"/api/settings/{key}",
        headers,
        {"value": text, "previous": bot.settings_store.get(key)},
    )
    assert response.status == 200
    assert bot.settings_store.get(key) == text
    [row] = await audit_rows(db)
    assert len(json.loads(row.after)["value"]) == AUDIT_TEXT_LIMIT


async def test_reset(client, bot, db) -> None:
    key = "thresholds.spam_message_count"
    default = bot.settings_store.get(key)
    await bot.settings_store.set(key, 9, actor_id=ADMIN_ID)
    headers = await headers_for(client, bot)
    response = await client.delete(
        f"/api/settings/{key}", headers=headers, data=json.dumps({"previous": 9})
    )
    assert response.status == 200
    assert (await response.json())["changed"] is False
    assert bot.settings_store.get(key) == default
    [row] = await audit_rows(db)
    assert row.action == "settings.reset"
    assert json.loads(row.before) == {"value": 9}
    assert json.loads(row.after) == {"value": default}
    # Nothing to reset: no new entry.
    response = await client.delete(
        f"/api/settings/{key}", headers=headers, data=json.dumps({"previous": default})
    )
    assert response.status == 200
    assert len(await audit_rows(db)) == 1


@pytest.mark.parametrize("body", ["not json", "{}", '{"value": 1, "previous": 1, "x": 1}'])
async def test_invalid_body(client, bot, body) -> None:
    headers = await headers_for(client, bot)
    response = await client.put(
        "/api/settings/thresholds.spam_message_count", headers=headers, data=body
    )
    assert response.status == 400


async def test_body_over_64_kb_is_refused(client, bot, db) -> None:
    headers = await headers_for(client, bot)
    body = json.dumps({"value": "x" * 70_000, "previous": None})
    response = await client.put("/api/settings/messages.welcome", headers=headers, data=body)
    assert response.status == 413
    assert (await response.json())["error_id"] is None
    assert await audit_rows(db) == []


# Channels and roles


async def test_channels_and_roles(client, bot) -> None:
    headers = await headers_for(client, bot, MOD_ID)
    response = await client.get("/api/guild/channels", headers=headers)
    assert (await response.json())["channels"] == [
        {"id": str(CHANNEL_ID), "name": "mod-log", "category": "Staff", "bot_can_post": True},
        {
            "id": str(MUTED_CHANNEL_ID),
            "name": "read-only",
            "category": "Staff",
            "bot_can_post": False,
        },
    ]
    response = await client.get("/api/guild/roles", headers=headers)
    roles = (await response.json())["roles"]
    assert [role["name"] for role in roles] == ["High", "Board", "Staff", "Member"]
    assert roles[3] == {"id": str(ROLE_ID), "name": "Member", "color": "#3498db", "problem": None}
    assert "reserved for staff" in roles[2]["problem"]


# Modules


async def test_list_modules(client, bot) -> None:
    await bot.modules.set_enabled("feeds", False)
    headers = await headers_for(client, bot, MOD_ID)
    response = await client.get("/api/modules", headers=headers)
    modules = {m["name"]: m for m in (await response.json())["modules"]}
    assert modules["feeds"] == {"name": "feeds", "enabled": False, "protected": False}
    for name in ("admin", "system", "panel"):
        assert modules[name]["protected"] is True


@pytest.mark.parametrize("name", ["admin", "system", "panel", "nope"])
async def test_protected_and_unknown_modules(client, bot, db, name) -> None:
    headers = await headers_for(client, bot)
    response = await put(client, f"/api/modules/{name}", headers, {"enabled": False})
    assert response.status == 400
    bot.set_module_enabled.assert_not_awaited()
    assert await audit_rows(db) == []


async def test_disable_a_module(client, bot, db) -> None:
    headers = await headers_for(client, bot)
    response = await put(client, "/api/modules/feeds", headers, {"enabled": False})
    assert response.status == 200
    body = await response.json()
    assert body["module"] == {"name": "feeds", "enabled": False, "protected": False}
    assert body["synced"] is True
    assert not bot.modules.is_enabled("feeds")
    bot.set_module_enabled.assert_awaited_once_with("feeds", False, actor_id=ADMIN_ID)
    [row] = await audit_rows(db)
    assert (row.action, row.target) == ("modules.update", "feeds")
    assert json.loads(row.before) == {"enabled": True}
    assert json.loads(row.after) == {"enabled": False}


async def test_failed_command_sync_is_reported(client, bot) -> None:
    bot.sync_ok = False
    headers = await headers_for(client, bot)
    response = await put(client, "/api/modules/moderation", headers, {"enabled": False})
    assert response.status == 200
    body = await response.json()
    assert body["synced"] is False
    assert body["message"] == SYNC_FAILED
    assert not bot.modules.is_enabled("moderation")


async def test_retry_after_a_failed_sync(client, bot, db) -> None:
    bot.sync_ok = False
    headers = await headers_for(client, bot)
    await put(client, "/api/modules/moderation", headers, {"enabled": False})
    bot.sync_ok = True
    # The same state again only retries the sync; the change is logged once.
    response = await put(client, "/api/modules/moderation", headers, {"enabled": False})
    assert (await response.json())["synced"] is True
    assert bot.set_module_enabled.await_count == 2
    assert len(await audit_rows(db)) == 1
