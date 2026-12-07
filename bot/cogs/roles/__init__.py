"""Roles cog: self-role panels with buttons or select menus (replaces Carl-bot reaction
roles)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bot.cogs.roles.cog import Roles

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot


async def setup(bot: PuszekBot) -> None:
    await bot.add_cog(Roles(bot))


__all__ = ["Roles"]
