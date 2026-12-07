"""Health and status commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.time import format_duration

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


class System(commands.Cog):
    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot

    def latency_ms(self) -> int | None:
        latency = self.bot.latency
        if latency != latency or latency == float("inf"):  # NaN or inf before connect
            return None
        return round(latency * 1000)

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
