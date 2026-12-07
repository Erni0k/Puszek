"""Logging cog: message, member and server logs (replaces Carl-bot logging)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.logging.cog import Logging

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Logging(bot))
