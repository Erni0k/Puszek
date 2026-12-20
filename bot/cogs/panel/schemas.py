"""Response bodies of the panel API. Discord IDs are strings: JavaScript numbers cannot
hold them."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr, StringConstraints

Level = Literal["moderator", "admin"]


class _Response(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ErrorResponse(_Response):
    error: str
    # Set for unexpected errors; the same ID is in the bot's log and channels.bot_errors.
    error_id: str | None = None


class HealthResponse(_Response):
    status: Literal["ok"] = "ok"


class ServerInfo(_Response):
    name: str
    # Discord CDN address of the server icon, or None when the server has none.
    icon: str | None


class MeResponse(_Response):
    id: str
    name: str
    avatar: str
    level: Level
    csrf_token: str
    server: ServerInfo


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
# --- events and announcements ------------------------------------------------------------
# Times come as ISO UTC and as text in the configured zone (``timezone``), the way the
# commands show them. Request bodies are checked here too; extra fields are refused.

Snowflake = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]
# The same limits as the /event create options.
Text40 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Text100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Text1000 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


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


class ChannelOption(_Response):
    id: str
    name: str


class EventItem(_Response):
    id: int
    title: str
    description: str
    location: str | None
    voice_channel_id: str | None
    channel_id: str
    start_at: datetime
    end_at: datetime
    start_local: str
    end_local: str
    weekly: bool
    status: str
    signups: int
    message_url: str | None


class EventList(_Response):
    timezone: str
    events: list[EventItem]
    channels: list[ChannelOption]
    voice_channels: list[ChannelOption]


class EventCreate(_Request):
    title: Text100
    description: Text1000
    start: Text40
    # A full date and time, or only HH:MM on the start day.
    end: Text40
    location: Text100 | None = None
    voice_channel_id: Snowflake | None = None
    # None: channels.events, or channels.announcements.
    channel_id: Snowflake | None = None
    weekly: bool = False


class EventCancelled(_Response):
    event: EventItem
    notified: int


class AttendanceEntry(_Response):
    """One row of the attendance export; the keys are the CSV columns."""

    user_id: str
    name: str
    signed_up: bool
    checked_in: bool
    checked_in_at: str | None


class Attendance(_Response):
    timezone: str
    event: EventItem
    rows: list[AttendanceEntry]


class AnnouncementCreate(_Request):
    channel_id: Snowflake
    role_id: Snowflake | None = None
    title: Annotated[str, StringConstraints(max_length=256)] | None = None
    content: Annotated[str, StringConstraints(max_length=4000)]
    # None posts now.
    send_at: Text40 | None = None
    dry_run: bool = False


class Mentions(_Response):
    everyone: bool
    users: bool
    roles: list[str]


class AnnouncementPreview(_Response):
    """The message as the bot would post it: ``content`` and the embed text are the exact
    strings Discord gets."""

    channel_id: str
    channel_name: str
    role_id: str | None
    role_name: str | None
    content: str | None
    embed_title: str | None
    embed_description: str | None
    allowed_mentions: Mentions
    warning: str | None
    send_at: datetime | None
    send_at_local: str | None


class ScheduledItem(_Response):
    id: int
    channel_id: str
    role_id: str | None
    title: str | None
    content: str
    send_at: datetime
    send_at_local: str
    created_by: str


class AnnouncementList(_Response):
    timezone: str
    scheduled: list[ScheduledItem]
    channels: list[ChannelOption]
    roles: list[ChannelOption]


class AnnouncementResult(_Response):
    status: Literal["preview", "posted", "scheduled"]
    preview: AnnouncementPreview
    message_url: str | None = None
    scheduled: ScheduledItem | None = None
