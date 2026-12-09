"""Knowledge cog: tags (replaces Carl-bot tags) and resource links."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.knowledge.cog import Knowledge

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Knowledge(bot))


__all__ = ["Knowledge"]
