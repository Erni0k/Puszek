"""Query parameters and response bodies of the panel's cases, logs, members and stats routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from bot.cogs.moderation.service import Action
from bot.cogs.panel.schemas import _Response

MAX_PAGE_SIZE = 100
MAX_MEMBER_RESULTS = 20
MAX_STATS_DAYS = 365

# The log channels the logging module stores events for.
StoredLogChannel = Literal["message_log", "member_log", "server_log", "mod_log"]


def _as_utc(value: datetime) -> datetime:
    """Times without a zone are UTC: the database stores UTC and SQLite drops the zone."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]
DiscordId = Annotated[int, Field(ge=1, lt=2**63)]


class _Query(BaseModel):
    """Query parameters. Unknown parameters are refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class _PagedQuery(_Query):
    page: int = Field(1, ge=1, le=10_000)
    page_size: int = Field(25, ge=1, le=MAX_PAGE_SIZE)
    since: UtcDatetime | None = None  # inclusive
    until: UtcDatetime | None = None  # exclusive

    @model_validator(mode="after")
    def _range(self) -> _PagedQuery:
        if self.since is not None and self.until is not None and self.since >= self.until:
            raise ValueError("since must be before until")
        return self


class CasesQuery(_PagedQuery):
    user_id: DiscordId | None = None
    moderator_id: DiscordId | None = None
    action: Action | None = None


class LogsQuery(_PagedQuery):
    kind: str | None = Field(None, min_length=1, max_length=40)
    log_channel: StoredLogChannel | None = None
    subject_id: DiscordId | None = None
    actor_id: DiscordId | None = None
    text: str | None = Field(None, min_length=1, max_length=200)


class MembersQuery(_Query):
    query: str = Field(min_length=1, max_length=100)


class StatsQuery(_Query):
    days: int = Field(30, ge=1, le=MAX_STATS_DAYS)


class ReasonBody(_Query):
    reason: str = Field(max_length=2000)


class CaseInfo(_Response):
    id: int
    action: str
    user_id: str
    user_name: str
    moderator_id: str
    moderator_name: str | None
    reason: str
    duration_seconds: int | None
    dm_sent: bool | None
    automatic: bool
    created_at: UtcDatetime
    edited_by: str | None
    edited_at: UtcDatetime | None


class CasePage(_Response):
    items: list[CaseInfo]
    total: int
    page: int
    page_size: int


class LogEventInfo(_Response):
    id: int
    kind: str
    log_channel: str
    channel_id: str | None
    subject_id: str | None
    actor_id: str | None
    content: str
    created_at: UtcDatetime


class LogPage(_Response):
    items: list[LogEventInfo]
    total: int
    page: int
    page_size: int
    # The log channels this person can see on Discord; only their events are listed.
    channels: list[str]


class MemberInfo(_Response):
    id: str
    name: str
    display_name: str
    avatar: str


class MembersResponse(_Response):
    members: list[MemberInfo]


class WeekStats(_Response):
    start: UtcDatetime
    cases: dict[str, int]
    # None when the person cannot read the member log on Discord.
    joins: int | None
    leaves: int | None
    rules_accepted: int
    check_ins: int


class EventStats(_Response):
    held: int
    cancelled: int
    signups: int
    check_ins: int


class StatsResponse(_Response):
    days: int
    since: UtcDatetime
    until: UtcDatetime
    cases: dict[str, int]
    # None when the person cannot read the member log on Discord.
    joins: int | None
    leaves: int | None
    rules_accepted: int
    events: EventStats
    weeks: list[WeekStats]
