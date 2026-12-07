"""System cog: health and status commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.system.cog import System

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(System(bot))
