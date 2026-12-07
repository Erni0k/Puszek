from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import discord
import pytest

from bot.cogs.system.cog import System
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
