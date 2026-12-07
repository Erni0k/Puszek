"""Configuration loading and validation.

Secrets and deployment settings come from the environment (or a local ``.env``
file) via pydantic-settings. Server layout (channels, roles, thresholds) comes
from a YAML file, validated with pydantic models.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Environment-based settings. Never log or display ``discord_token``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    discord_token: SecretStr
    guild_id: PositiveInt
    database_url: str = "sqlite+aiosqlite:///data/puszek.db"
    log_level: LogLevel = "INFO"
    config_path: Path = Path("config.yaml")

    @field_validator("discord_token")
    @classmethod
    def _token_not_blank(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ChannelsConfig(_Strict):
    """Channel IDs. ``None`` means the feature using the channel is inactive."""

    welcome: PositiveInt | None = None
    rules: PositiveInt | None = None
    announcements: PositiveInt | None = None
    mod_log: PositiveInt | None = None
    audit_log: PositiveInt | None = None
    bot_log: PositiveInt | None = None


class RolesConfig(_Strict):
    """Role IDs used for permission checks."""

    board: list[PositiveInt] = Field(default_factory=list)
    moderators: list[PositiveInt] = Field(default_factory=list)
    member: PositiveInt | None = None


class ThresholdsConfig(_Strict):
    """Numeric limits used by moderation features."""

    raid_join_count: PositiveInt = 10
    raid_join_window_seconds: PositiveInt = 60
    spam_message_count: PositiveInt = 6
    spam_window_seconds: PositiveInt = 8
    max_mentions_per_message: PositiveInt = 5
    warns_before_timeout: PositiveInt = 3


class BotConfig(_Strict):
    """Server layout loaded from ``config.yaml``."""

    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    roles: RolesConfig = Field(default_factory=RolesConfig)
    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)


class ConfigError(Exception):
    """Raised when the YAML config file is missing or invalid."""


def load_bot_config(path: Path) -> BotConfig:
    """Load and validate the YAML config file."""
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"Top level of {path} must be a mapping")
    return BotConfig.model_validate(data)
