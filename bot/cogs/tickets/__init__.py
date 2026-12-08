"""Tickets cog: support tickets in private threads or channels, anonymous reports."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.tickets.cog import Tickets

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Tickets(bot))


__all__ = ["Tickets"]
