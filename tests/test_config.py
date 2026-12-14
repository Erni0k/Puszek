from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from bot.config import BotConfig, ConfigError, Settings, load_bot_config

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("GUILD_ID", "123456789")
    monkeypatch.setenv("LOG_LEVEL", "debug")

    settings = Settings(_env_file=None)

    assert settings.guild_id == 123456789
    assert settings.log_level == "DEBUG"
    assert settings.database_url.startswith("sqlite+aiosqlite://")
    assert "test-token" not in repr(settings)
    assert "test-token" not in str(settings.discord_token)


def test_settings_require_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GUILD_ID", "1")
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)
    assert any(err["loc"] == ("discord_token",) for err in exc_info.value.errors())


@pytest.mark.parametrize("token", ["", "   "])
def test_settings_reject_blank_token(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", token)
    monkeypatch.setenv("GUILD_ID", "1")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("guild_id", ["0", "-5", "abc"])
def test_settings_reject_bad_guild_id(monkeypatch: pytest.MonkeyPatch, guild_id: str) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "x")
    monkeypatch.setenv("GUILD_ID", guild_id)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_secret_values_include_optional_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("GUILD_ID", "1")
    monkeypatch.setenv("NVD_API_KEY", "  ")
    assert Settings(_env_file=None).secret_values() == ["test-token"]
    monkeypatch.setenv("NVD_API_KEY", "nvd-key")
    monkeypatch.setenv("TICKET_HASH_SALT", "s" * 32)
    assert Settings(_env_file=None).secret_values() == ["test-token", "s" * 32, "nvd-key"]


def test_heartbeat_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("GUILD_ID", "1")
    assert Settings(_env_file=None).heartbeat_hosts() == []
    url = "https://hc-ping.com/0f9a2c1e-1111-2222-3333-444455556666"
    monkeypatch.setenv("HEARTBEAT_URL", f" {url} ")
    settings = Settings(_env_file=None)
    assert settings.heartbeat_hosts() == ["hc-ping.com"]
    assert url in settings.secret_values()


@pytest.mark.parametrize(
    "url",
    ["http://hc-ping.com/x", "https://user:pw@hc-ping.com/x", "https://hc-ping.com:8443/x", "x"],
)
def test_heartbeat_url_rejected(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("GUILD_ID", "1")
    monkeypatch.setenv("HEARTBEAT_URL", url)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_reject_bad_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "x")
    monkeypatch.setenv("GUILD_ID", "1")
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_example_config_is_valid() -> None:
    config = load_bot_config(REPO_ROOT / "config.example.yaml")
    assert config == BotConfig()


def test_env_example_lists_required_keys() -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for key in ("DISCORD_TOKEN", "GUILD_ID", "DATABASE_URL", "LOG_LEVEL"):
        assert f"{key}=" in text


def test_load_config_values(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        "channels:\n  mod_log: 111\nroles:\n  board: [222, 333]\n"
        "thresholds:\n  raid_join_count: 4\n",
        encoding="utf-8",
    )
    config = load_bot_config(path)
    assert config.channels.mod_log == 111
    assert config.channels.welcome is None
    assert config.roles.board == [222, 333]
    assert config.thresholds.raid_join_count == 4


def test_empty_config_uses_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("", encoding="utf-8")
    assert load_bot_config(path) == BotConfig()


def test_missing_config_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_bot_config(tmp_path / "nope.yaml")


@pytest.mark.parametrize(
    "content",
    [
        "channels:\n  mod_logg: 1\n",  # typo -> unknown key
        "roles:\n  board: [-1]\n",
        "thresholds:\n  raid_join_count: 0\n",
        "channels:\n  welcome: not-an-id\n",
    ],
)
def test_invalid_config_rejected(tmp_path: Path, content: str) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValidationError):
        load_bot_config(path)


@pytest.mark.parametrize("content", ["- a\n- b\n", "channels: [\n"])
def test_malformed_yaml_rejected(tmp_path: Path, content: str) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_bot_config(path)
