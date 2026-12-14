"""Health and status commands, and the heartbeat for external uptime monitoring."""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.core.http import HttpError
from bot.utils.time import format_duration

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 60


class System(commands.Cog):
    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        if self.bot.settings.heartbeat_url is not None:
            self.heartbeat_task.start()

    async def cog_unload(self) -> None:
        self.heartbeat_task.cancel()

    def latency_ms(self) -> int | None:
        latency = self.bot.latency
        if not math.isfinite(latency):  # NaN or inf before connect
            return None
        return round(latency * 1000)

    def is_online(self) -> bool:
        """Connected to the gateway and receiving heartbeat acks from Discord."""
        return self.bot.is_ready() and not self.bot.is_closed() and self.latency_ms() is not None

    @tasks.loop(seconds=HEARTBEAT_SECONDS)
    async def heartbeat_task(self) -> None:
        # Skipping pings while offline is what makes the monitoring service alert.
        if not self.is_online() or self.bot.settings.heartbeat_url is None:
            return
        try:
            response = await self.bot.web.get(self.bot.settings.heartbeat_url.get_secret_value())
        except (HttpError, TimeoutError, aiohttp.ClientError) as exc:
            log.warning("Heartbeat ping failed: %s", type(exc).__name__)
            return
        if not response.ok:
            log.warning("Heartbeat ping failed: HTTP %s", response.status)

    def build_status_embed(self) -> discord.Embed:
        uptime = discord.utils.utcnow() - self.bot.started_at
        latency = self.latency_ms()
        embed = discord.Embed(title="Puszek status", colour=discord.Colour.blurple())
        embed.add_field(name="Version", value=self.bot.version)
        embed.add_field(name="Uptime", value=format_duration(uptime))
        embed.add_field(name="Latency", value=f"{latency} ms" if latency is not None else "n/a")
        return embed

    @app_commands.command(name="ping", description="Check if the bot responds.")
    async def ping(self, interaction: discord.Interaction) -> None:
        latency = self.latency_ms()
        text = f"Pong! {latency} ms" if latency is not None else "Pong!"
        await interaction.response.send_message(text, ephemeral=True)

    @app_commands.command(name="status", description="Show bot version, uptime and latency.")
    async def status(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(embed=self.build_status_embed(), ephemeral=True)
