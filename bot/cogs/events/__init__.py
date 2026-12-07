"""Events cog: club events with Discord scheduled events, sign-ups, reminders and
attendance."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.events.cog import Events

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Events(bot))


__all__ = ["Events"]
