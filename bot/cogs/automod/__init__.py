"""Automod cog: spam, phishing links, invites, compromised accounts, dangerous
attachments and pasted secrets, plus Discord AutoMod rule sync (replaces the MEE6 and
Carl-bot automod)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.automod.cog import Automod

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


def get_automod(bot: PuszekBot) -> Automod | None:
    """The automod cog for modules that repost member text. ``None`` when it is not loaded
    or disabled."""
    cog = bot.get_cog("Automod")
    if not isinstance(cog, Automod) or not bot.modules.is_enabled_for(cog):
        return None
    return cog


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Automod(bot))


__all__ = ["Automod", "get_automod"]
