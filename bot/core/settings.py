"""Runtime settings: typed overrides of ``config.yaml`` values stored in the database.

Only keys in :data:`SPECS` can be changed. Staff roles (``roles.board``,
``roles.moderators``), cooldowns and the HTTP allowlist are deliberately absent: they
can only be changed in ``config.yaml``, so nobody can raise their own staff level or
widen the bot's network access from Discord.
"""

from __future__ import annotations

import enum
import logging
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot.config import BotConfig
from bot.core.models import Setting

log = logging.getLogger(__name__)

SettingValue = int | str | None


class SettingType(enum.StrEnum):
    CHANNEL = "channel"
    ROLE = "role"
    INT = "int"
    TEXT = "text"


@dataclass(frozen=True, slots=True)
class SettingSpec:
    key: str
    type: SettingType
    description: str = ""
    nullable: bool = False
    minimum: int = 1
    maximum: int = 100_000
    max_length: int = 1000

    def default(self, config: BotConfig) -> SettingValue:
        section, name = self.key.split(".", 1)
        return getattr(getattr(config, section), name)


def _section_specs(
    section: str, model: type[BaseModel], type_: SettingType, *, nullable: bool, **kwargs: Any
) -> list[SettingSpec]:
    return [
        SettingSpec(
            key=f"{section}.{name}",
            type=type_,
            description=field.description or "",
            nullable=nullable,
            **kwargs,
        )
        for name, field in model.model_fields.items()
    ]


def _build_specs() -> dict[str, SettingSpec]:
    from bot.config import ChannelsConfig, MessagesConfig, ThresholdsConfig

    specs = [
        *_section_specs("channels", ChannelsConfig, SettingType.CHANNEL, nullable=True),
        SettingSpec("roles.member", SettingType.ROLE, "Role given after accepting the rules", True),
        SettingSpec("roles.newcomer", SettingType.ROLE, "Role for quarantined new accounts", True),
        *_section_specs("thresholds", ThresholdsConfig, SettingType.INT, nullable=False),
        *_section_specs("messages", MessagesConfig, SettingType.TEXT, nullable=False),
        SettingSpec(
            "onboarding.quarantine_days",
            SettingType.INT,
            "Accounts younger than this many days are quarantined (0 = off)",
            minimum=0,
            maximum=365,
        ),
        SettingSpec(
            "starboard.threshold",
            SettingType.INT,
            "Stars a message needs to reach the starboard",
            maximum=100,
        ),
    ]
    return {spec.key: spec for spec in specs}


SPECS: dict[str, SettingSpec] = _build_specs()

NONE_WORDS = frozenset({"none", "null", "off", "-"})
_CHANNEL_RE = re.compile(r"^(?:<#(\d{15,21})>|(\d{15,21}))$")
_ROLE_RE = re.compile(r"^(?:<@&(\d{15,21})>|(\d{15,21}))$")


class SettingError(ValueError):
    """Invalid key or value. The message is safe to show to the user."""


def get_spec(key: str) -> SettingSpec:
    spec = SPECS.get(key.strip().lower())
    if spec is None:
        raise SettingError(f"Unknown setting `{key[:100]}`. Use /config view to list settings.")
    return spec


def parse_value(spec: SettingSpec, raw: str) -> SettingValue:
    """Parse user input for ``spec``. Raises :class:`SettingError` on invalid input.

    Channel and role values come back as IDs; whether they exist in the guild and are
    safe to use is checked separately by the caller.
    """
    text = raw.strip()
    if spec.type is not SettingType.TEXT and text.lower() in NONE_WORDS:
        if not spec.nullable:
            raise SettingError(f"`{spec.key}` cannot be empty.")
        return None

    if spec.type in (SettingType.CHANNEL, SettingType.ROLE):
        pattern = _CHANNEL_RE if spec.type is SettingType.CHANNEL else _ROLE_RE
        match = pattern.fullmatch(text)
        if not match:
            raise SettingError(f"`{spec.key}` needs a {spec.type.value} mention or ID.")
        return int(match.group(1) or match.group(2))

    if spec.type is SettingType.INT:
        if not re.fullmatch(r"[+-]?\d{1,12}", text):
            raise SettingError(f"`{spec.key}` needs a whole number.")
        number = int(text)
        if not spec.minimum <= number <= spec.maximum:
            raise SettingError(f"`{spec.key}` must be between {spec.minimum} and {spec.maximum}.")
        return number

    if not text:
        raise SettingError(f"`{spec.key}` cannot be empty.")
    if len(text) > spec.max_length:
        raise SettingError(f"`{spec.key}` can be at most {spec.max_length} characters.")
    return text


def serialize(value: SettingValue) -> str | None:
    return None if value is None else str(value)


def deserialize(spec: SettingSpec, stored: str | None) -> SettingValue:
    if stored is None:
        return None
    if spec.type is SettingType.TEXT:
        return stored
    return int(stored)


class SettingsStore:
    """Effective settings: database override if present, otherwise ``config.yaml``.

    Overrides are cached in memory after :meth:`load`, so :meth:`get` is synchronous.
    """

    def __init__(self, session_factory: async_sessionmaker, config: BotConfig) -> None:
        self._session_factory = session_factory
        self._config = config
        self._overrides: dict[str, SettingValue] = {}

    async def load(self) -> None:
        async with self._session_factory() as session:
            rows = (await session.scalars(select(Setting))).all()
        overrides: dict[str, SettingValue] = {}
        for row in rows:
            spec = SPECS.get(row.key)
            if spec is None or spec.type.value != row.value_type:
                log.warning("Ignoring stored setting %s: unknown key or type changed", row.key)
                continue
            try:
                overrides[row.key] = deserialize(spec, row.value)
            except ValueError:
                log.warning("Ignoring stored setting %s: invalid value", row.key)
        self._overrides = overrides

    def get(self, key: str) -> Any:
        spec = SPECS[key]
        if key in self._overrides:
            return self._overrides[key]
        return spec.default(self._config)

    def is_overridden(self, key: str) -> bool:
        return key in self._overrides

    async def set(self, key: str, value: SettingValue, *, actor_id: int | None = None) -> None:
        spec = SPECS[key]
        async with self._session_factory() as session, session.begin():
            row = await session.get(Setting, key)
            if row is None:
                row = Setting(key=key, value_type=spec.type.value)
                session.add(row)
            row.value_type = spec.type.value
            row.value = serialize(value)
            row.updated_by = actor_id
        self._overrides[key] = value

    async def reset(self, key: str) -> bool:
        """Remove the override so the ``config.yaml`` value applies again."""
        SPECS[key]
        async with self._session_factory() as session, session.begin():
            result = await session.execute(delete(Setting).where(Setting.key == key))
        self._overrides.pop(key, None)
        return bool(result.rowcount)
