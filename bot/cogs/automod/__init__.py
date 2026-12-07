"""Automod cog: spam, phishing links, invites, compromised accounts, dangerous
attachments and pasted secrets, plus Discord AutoMod rule sync (replaces the MEE6 and
Carl-bot automod)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.automod.cog import Automod

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Automod(bot))


__all__ = ["Automod"]
