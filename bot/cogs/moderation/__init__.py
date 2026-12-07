"""Moderation cog: cases, escalation, temporary bans, purge and locks (replaces MEE6 and
Carl-bot moderation)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.moderation.cog import Moderation
from bot.cogs.moderation.service import ModerationService

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


def get_moderation(bot: PuszekBot) -> ModerationService | None:
    """The moderation service for other modules (e.g. antiraid calling ``lockdown``).

    ``None`` when the cog is not loaded or the module is disabled.
    """
    cog = bot.get_cog("Moderation")
    if not isinstance(cog, Moderation) or not bot.modules.is_enabled_for(cog):
        return None
    return cog.service


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Moderation(bot))


__all__ = ["Moderation", "ModerationService", "get_moderation"]
