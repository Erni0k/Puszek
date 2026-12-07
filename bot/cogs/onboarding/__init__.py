"""Onboarding cog: welcome message, rules acceptance, the form after it and quarantine
of new accounts (replaces MEE6 and Carl-bot welcome messages)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.onboarding.cog import Onboarding

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Onboarding(bot))


__all__ = ["Onboarding"]
