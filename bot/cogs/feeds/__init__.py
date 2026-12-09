"""Feeds cog: security news (RSS), CISA KEV alerts with keyword DMs and NVD CVE lookups."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.feeds.cog import Feeds

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Feeds(bot))


__all__ = ["Feeds"]
