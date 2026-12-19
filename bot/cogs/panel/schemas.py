"""Response bodies of the panel API. Discord IDs are strings: JavaScript numbers cannot
hold them."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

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
