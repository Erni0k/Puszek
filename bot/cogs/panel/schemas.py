"""Response bodies of the panel API. Discord IDs are strings: JavaScript numbers cannot
hold them."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr

Level = Literal["moderator", "admin"]


class _Response(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ErrorResponse(_Response):
    error: str
    # Set for unexpected errors; the same ID is in the bot's log and channels.bot_errors.
    error_id: str | None = None


class HealthResponse(_Response):
    status: Literal["ok"] = "ok"


class MeResponse(_Response):
    id: str
    name: str
    avatar: str
    level: Level
    csrf_token: str


class ModuleStatus(_Response):
    name: str
    enabled: bool
    protected: bool


class StatusResponse(_Response):
    version: str
    started_at: datetime
    uptime_seconds: int
    latency_ms: int | None
    member_count: int | None
    modules: list[ModuleStatus]


class LogoutResponse(_Response):
    status: Literal["logged_out"] = "logged_out"


# Settings and modules (routes_settings.py)

# Channel and role values are ID strings, numbers are numbers, text is text.
SettingApiValue = StrictStr | StrictInt | None


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Setting(_Response):
    key: str
    section: str
    type: Literal["channel", "role", "int", "text"]
    description: str
    value: SettingApiValue
    default: SettingApiValue
    changed: bool
    nullable: bool
    minimum: int
    maximum: int
    max_length: int


class SettingsResponse(_Response):
    settings: list[Setting]


class SettingUpdateRequest(_Request):
    value: SettingApiValue
    # The value the change is based on; 409 if the setting holds something else now.
    previous: SettingApiValue


class SettingResetRequest(_Request):
    previous: SettingApiValue


class GuildChannel(_Response):
    id: str
    name: str
    category: str | None
    # Whether the bot can post there (View Channel, Send Messages, Embed Links).
    bot_can_post: bool


class GuildChannelsResponse(_Response):
    channels: list[GuildChannel]


class GuildRole(_Response):
    id: str
    name: str
    color: str | None
    # Why the bot may not hand out the role for the user asking, or None.
    problem: str | None


class GuildRolesResponse(_Response):
    roles: list[GuildRole]


class ModulesResponse(_Response):
    modules: list[ModuleStatus]


class ModuleUpdateRequest(_Request):
    enabled: StrictBool


class ModuleUpdateResponse(_Response):
    module: ModuleStatus
    # False when the state is saved but Discord kept the old command list.
    synced: bool
    message: str
