"""Anti-raid and anti-nuke cog: join spike lockdown, limits on destructive actions,
security alerts and daily server structure backups."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.antiraid.cog import Antiraid

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Antiraid(bot))


__all__ = ["Antiraid"]
