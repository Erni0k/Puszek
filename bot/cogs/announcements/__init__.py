"""Announcements cog: announcements with preview, role ping and scheduling, and polls."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.announcements.cog import Announcements

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Announcements(bot))


__all__ = ["Announcements"]
