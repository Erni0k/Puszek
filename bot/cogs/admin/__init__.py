"""Admin cog: /config and /module."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.admin.cog import Admin

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Admin(bot))
