"""Starboard cog: messages with enough stars are copied to the starboard channel."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.starboard.cog import Starboard

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Starboard(bot))


__all__ = ["Starboard"]
