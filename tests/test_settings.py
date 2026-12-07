from __future__ import annotations

import pytest

from bot.config import BotConfig, ChannelsConfig
from bot.core.modules import ModuleRegistry, module_of
from bot.core.settings import (
    SPECS,
    SettingError,
    SettingsStore,
    SettingType,
    get_spec,
    parse_value,
)
from bot.db.base import Base, create_engine, create_session_factory

CHANNEL_ID = 123456789012345678
ROLE_ID = 223456789012345678


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


def test_staff_roles_and_security_settings_not_editable() -> None:
    for key in ("roles.board", "roles.moderators", "http.allowed_domains", "cooldowns.button_rate"):
        assert key not in SPECS
        with pytest.raises(SettingError):
            get_spec(key)


def test_spec_types() -> None:
    assert SPECS["channels.mod_log"].type is SettingType.CHANNEL
    assert SPECS["roles.member"].type is SettingType.ROLE
    assert SPECS["thresholds.raid_join_count"].type is SettingType.INT
    assert SPECS["messages.welcome"].type is SettingType.TEXT


@pytest.mark.parametrize("raw", [f"<#{CHANNEL_ID}>", str(CHANNEL_ID), f"  {CHANNEL_ID} "])
def test_parse_channel(raw: str) -> None:
    assert parse_value(SPECS["channels.mod_log"], raw) == CHANNEL_ID


@pytest.mark.parametrize("raw", [f"<@&{ROLE_ID}>", str(ROLE_ID)])
def test_parse_role(raw: str) -> None:
    assert parse_value(SPECS["roles.member"], raw) == ROLE_ID


@pytest.mark.parametrize(
    ("key", "raw"),
    [
        ("channels.mod_log", f"<@&{CHANNEL_ID}>"),  # role mention for a channel
        ("channels.mod_log", "general"),
        ("channels.mod_log", "12"),
        ("roles.member", f"<#{ROLE_ID}>"),
        ("roles.member", f"<@{ROLE_ID}>"),  # user mention
        ("thresholds.raid_join_count", "abc"),
        ("thresholds.raid_join_count", "0"),
        ("thresholds.raid_join_count", "-3"),
        ("thresholds.raid_join_count", "1.5"),
        ("thresholds.raid_join_count", "100001"),
        ("thresholds.raid_join_count", "none"),  # not nullable
        ("messages.welcome", "   "),
        ("messages.welcome", "x" * 1001),
    ],
)
def test_parse_rejects(key: str, raw: str) -> None:
    with pytest.raises(SettingError):
        parse_value(SPECS[key], raw)


def test_parse_int_and_text() -> None:
    assert parse_value(SPECS["thresholds.raid_join_count"], " 15 ") == 15
    assert parse_value(SPECS["messages.welcome"], " Hi {member} ") == "Hi {member}"
    assert parse_value(SPECS["messages.welcome"], "none") == "none"


@pytest.mark.parametrize("raw", ["none", "OFF", "null", "-"])
def test_parse_clears_nullable(raw: str) -> None:
    assert parse_value(SPECS["channels.mod_log"], raw) is None


def test_legacy_channel_keys_still_load() -> None:
    channels = ChannelsConfig.model_validate({"bot_log": 1, "audit_log": 2})
    assert channels.bot_errors == 1
    assert channels.server_log == 2


async def test_store_defaults_overrides_and_persistence(db) -> None:
    config = BotConfig.model_validate({"channels": {"mod_log": 5}})
    store = SettingsStore(db, config)
    await store.load()
    assert store.get("channels.mod_log") == 5
    assert not store.is_overridden("channels.mod_log")

    await store.set("channels.mod_log", CHANNEL_ID, actor_id=1)
    await store.set("thresholds.raid_join_count", 3)
    await store.set("messages.welcome", "Hello")
    await store.set("channels.welcome", None)

    fresh = SettingsStore(db, config)
    await fresh.load()
    assert fresh.get("channels.mod_log") == CHANNEL_ID
    assert fresh.get("thresholds.raid_join_count") == 3
    assert fresh.get("messages.welcome") == "Hello"
    assert fresh.get("channels.welcome") is None
    assert fresh.is_overridden("channels.welcome")

    assert await fresh.reset("channels.mod_log") is True
    assert fresh.get("channels.mod_log") == 5
    assert await fresh.reset("channels.mod_log") is False


async def test_module_registry(db) -> None:
    modules = ModuleRegistry(db)
    await modules.load()
    assert modules.is_enabled("news")
    await modules.set_enabled("news", False)
    fresh = ModuleRegistry(db)
    await fresh.load()
    assert not fresh.is_enabled("news")
    await fresh.set_enabled("news", True)
    assert fresh.is_enabled("news")
    with pytest.raises(ValueError):
        await fresh.set_enabled("admin", False)
    assert fresh.is_enabled("admin")


def test_module_of() -> None:
    from bot.cogs.system.cog import System

    assert module_of(System.__new__(System)) == "system"
    assert module_of(object()) is None
