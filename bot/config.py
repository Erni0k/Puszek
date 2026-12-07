"""Configuration loading and validation.

Secrets and deployment settings come from the environment (or a local ``.env``
file) via pydantic-settings. Server layout (channels, roles, thresholds) comes
from a YAML file, validated with pydantic models.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    SecretStr,
    field_validator,
    model_validator,
)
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


# Old channel keys that were renamed; still accepted so existing configs stay valid.
_LEGACY_CHANNEL_KEYS = {"audit_log": "server_log", "bot_log": "bot_errors"}


class ChannelsConfig(_Strict):
    """Channel IDs. ``None`` means the feature using the channel is inactive."""

    welcome: PositiveInt | None = None
    rules: PositiveInt | None = None
    announcements: PositiveInt | None = None
    mod_log: PositiveInt | None = None
    message_log: PositiveInt | None = None
    member_log: PositiveInt | None = None
    server_log: PositiveInt | None = None
    bot_errors: PositiveInt | None = None

    @model_validator(mode="before")
    @classmethod
    def _rename_legacy_keys(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for old, new in _LEGACY_CHANNEL_KEYS.items():
            if old in data:
                value = data.pop(old)
                data.setdefault(new, value)
        return data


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

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_keys(cls, data: Any) -> Any:
        # Replaced by ``moderation.escalation``; still accepted so old configs stay valid.
        if isinstance(data, dict) and "warns_before_timeout" in data:
            data = {k: v for k, v in data.items() if k != "warns_before_timeout"}
        return data


class MessagesConfig(_Strict):
    """Texts the bot posts. Editable at runtime with ``/config set``."""

    welcome: str = Field(default="Welcome to the server, {member}!", min_length=1, max_length=1000)


class CooldownsConfig(_Strict):
    """Per-user rate limits: at most ``*_rate`` uses per ``*_per_seconds``."""

    command_rate: PositiveInt = 5
    command_per_seconds: PositiveInt = 10
    button_rate: PositiveInt = 5
    button_per_seconds: PositiveInt = 5


_DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class HttpConfig(_Strict):
    """Outgoing HTTP. Only HTTPS requests to ``allowed_domains`` are made.

    An entry matches that exact host; ``*.example.com`` matches subdomains only.
    """

    allowed_domains: list[str] = Field(default_factory=list)
    max_response_bytes: PositiveInt = 2_000_000

    @field_validator("allowed_domains")
    @classmethod
    def _valid_domains(cls, value: list[str]) -> list[str]:
        cleaned = [d.strip().lower().rstrip(".") for d in value]
        for domain in cleaned:
            if not _DOMAIN_RE.fullmatch(domain):
                raise ValueError(f"invalid domain: {domain!r}")
        return cleaned


class LoggingConfig(_Strict):
    """Logging module: what to skip and how long stored events are kept."""

    ignore_bots: bool = True
    ignored_channels: list[PositiveInt] = Field(default_factory=list)
    retention_days: PositiveInt = 90


# Discord limits: timeouts last at most 28 days.
MAX_TIMEOUT_MINUTES = 28 * 24 * 60


class EscalationStep(_Strict):
    """Action taken automatically once a member has ``warns`` warnings in the window."""

    warns: PositiveInt
    action: Literal["timeout", "kick", "ban"]
    # Timeout length (required for timeouts) or ban length (empty means permanent).
    duration_minutes: PositiveInt | None = None

    @model_validator(mode="after")
    def _check_duration(self) -> EscalationStep:
        if self.action == "timeout":
            if self.duration_minutes is None:
                raise ValueError("a timeout step needs duration_minutes")
            if self.duration_minutes > MAX_TIMEOUT_MINUTES:
                raise ValueError(f"timeouts last at most {MAX_TIMEOUT_MINUTES} minutes")
        if self.action == "kick" and self.duration_minutes is not None:
            raise ValueError("a kick step takes no duration_minutes")
        return self


def _default_escalation() -> list[EscalationStep]:
    return [
        EscalationStep(warns=3, action="timeout", duration_minutes=60),
        EscalationStep(warns=5, action="kick"),
    ]


class ModerationConfig(_Strict):
    """Moderation module: warning escalation and the text sent to punished members."""

    escalation_window_days: PositiveInt = 30
    escalation: list[EscalationStep] = Field(default_factory=_default_escalation)
    appeal_message: str = Field(
        default=(
            "If you think this was a mistake, you can appeal by opening a ticket on the "
            "server, or by contacting a board member if you cannot access it."
        ),
        min_length=1,
        max_length=1000,
    )

    @field_validator("escalation")
    @classmethod
    def _unique_sorted_steps(cls, value: list[EscalationStep]) -> list[EscalationStep]:
        counts = [step.warns for step in value]
        if len(counts) != len(set(counts)):
            raise ValueError("each escalation step needs a different warns value")
        return sorted(value, key=lambda step: step.warns)


class BotConfig(_Strict):
    """Server layout loaded from ``config.yaml``."""

    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    roles: RolesConfig = Field(default_factory=RolesConfig)
    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)
    messages: MessagesConfig = Field(default_factory=MessagesConfig)
    cooldowns: CooldownsConfig = Field(default_factory=CooldownsConfig)
    http: HttpConfig = Field(default_factory=HttpConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    moderation: ModerationConfig = Field(default_factory=ModerationConfig)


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
