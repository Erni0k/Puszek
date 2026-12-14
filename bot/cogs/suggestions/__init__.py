"""Suggestions cog: suggestion box with voting and status changes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.suggestions.cog import Suggestions

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Suggestions(bot))


__all__ = ["Suggestions"]
