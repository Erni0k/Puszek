"""Panel cog: the web panel's HTTP server, started only with ``panel.enabled``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.panel.cog import Panel

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Panel(bot))
