from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pydantic import SecretStr

from bot.cogs.system.cog import System
from bot.core.http import DisallowedURLError
from bot.utils.time import format_duration


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0s"),
        (59, "59s"),
        (61, "1m 1s"),
        (3_600, "1h 0m 0s"),
        (90_061, "1d 1h 1m 1s"),
        (-5, "0s"),
    ],
)
def test_format_duration(seconds: int, expected: str) -> None:
    assert format_duration(timedelta(seconds=seconds)) == expected


def make_cog(latency: float) -> System:
    bot = MagicMock()
    bot.latency = latency
    bot.version = "1.2.3"
    bot.started_at = discord.utils.utcnow() - timedelta(minutes=5)
    return System(bot)


def test_status_embed() -> None:
    embed = make_cog(0.0421).build_status_embed()
    fields = {f.name: f.value for f in embed.fields}
    assert fields["Version"] == "1.2.3"
    assert fields["Latency"] == "42 ms"
    assert fields["Uptime"].startswith("5m")


@pytest.mark.parametrize("latency", [float("nan"), float("inf")])
def test_latency_unknown(latency: float) -> None:
    assert make_cog(latency).latency_ms() is None


def test_commands_registered() -> None:
    names = {cmd.name for cmd in make_cog(0).get_app_commands()}
    assert names == {"ping", "status"}


HEARTBEAT = "https://hc-ping.com/abc"


def make_heartbeat_cog(*, ready: bool = True, latency: float = 0.05) -> System:
    cog = make_cog(latency)
    cog.bot.is_ready.return_value = ready
    cog.bot.is_closed.return_value = False
    cog.bot.web.get = AsyncMock(return_value=MagicMock(ok=True))
    return cog


async def test_heartbeat_pings_when_online() -> None:
    cog = make_heartbeat_cog()
    await cog.heartbeat_task.coro(cog, HEARTBEAT)
    cog.bot.web.get.assert_awaited_once_with(HEARTBEAT)


@pytest.mark.parametrize(("ready", "latency"), [(False, 0.05), (True, float("inf"))])
async def test_heartbeat_skipped_when_offline(ready: bool, latency: float) -> None:
    cog = make_heartbeat_cog(ready=ready, latency=latency)
    await cog.heartbeat_task.coro(cog, HEARTBEAT)
    cog.bot.web.get.assert_not_awaited()


async def test_heartbeat_failure_does_not_log_url(caplog: pytest.LogCaptureFixture) -> None:
    cog = make_heartbeat_cog()
    cog.bot.web.get.side_effect = DisallowedURLError(f"Host in {HEARTBEAT} not allowed")
    await cog.heartbeat_task.coro(cog, HEARTBEAT)
    assert "Heartbeat ping failed" in caplog.text
    assert HEARTBEAT not in caplog.text


@pytest.mark.parametrize("url", [None, HEARTBEAT])
async def test_heartbeat_starts_only_with_url(
    monkeypatch: pytest.MonkeyPatch, url: str | None
) -> None:
    cog = make_cog(0.05)
    cog.bot.settings.heartbeat_url = SecretStr(url) if url else None
    start = MagicMock()
    monkeypatch.setattr(type(cog.heartbeat_task), "start", start)
    await cog.cog_load()
    if url:
        start.assert_called_once_with(HEARTBEAT)
    else:
        start.assert_not_called()
