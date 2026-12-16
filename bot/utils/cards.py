"""Cards: bot replies built from Discord's layout components (Components V2).

Escaping works as in :mod:`bot.utils.embeds`: text is untrusted unless it is wrapped in
:class:`Trusted`. Unlike embeds, mentions in a card can ping, so send every card with
:func:`send_card` or pass ``allowed_mentions=NO_MENTIONS`` yourself. A message holds at most
4000 characters and 40 components, counted over the whole card.
"""

from __future__ import annotations

from typing import Any

import discord

from bot.core.cooldowns import CooldownLayout
from bot.utils.embeds import TITLE_LIMIT, Colour, Trusted, safe

NO_MENTIONS = discord.AllowedMentions.none()

# Leaves room for the title and footer. Fits the longest user text (a 1000 character note)
# with every character escaped.
BLOCK_LIMIT = 3000


def small(*lines: object) -> Trusted:
    """Lines of small grey text, escaped one by one."""
    return Trusted("\n".join(f"-# {safe(line, BLOCK_LIMIT)}" for line in lines))


def labelled(label: str, value: object) -> Trusted:
    """A bold label with the escaped value below it."""
    return Trusted(f"**{label}**\n{safe(value, BLOCK_LIMIT)}")


def make_card(
    title: object,
    subtitle: object | None = None,
    *blocks: object,
    colour: discord.Colour = Colour.INFO,
    thumbnail: str | None = None,
) -> discord.ui.Container[Any]:
    """A card: the title and subtitle, then each block below a separator line."""
    header = f"### {safe(title, TITLE_LIMIT)}"
    if subtitle is not None:
        header += f"\n{safe(subtitle, BLOCK_LIMIT)}"
    card: discord.ui.Container[Any] = discord.ui.Container(accent_colour=colour)
    if thumbnail is None:
        card.add_item(discord.ui.TextDisplay(header))
    else:
        card.add_item(discord.ui.Section(header, accessory=discord.ui.Thumbnail(thumbnail)))
    for block in blocks:
        card.add_item(discord.ui.Separator())
        card.add_item(discord.ui.TextDisplay(safe(block, BLOCK_LIMIT)))
    return card


def card_view(
    title: object, text: object, *, colour: discord.Colour = Colour.INFO
) -> CooldownLayout:
    """A card without buttons, ready to send."""
    view = CooldownLayout()
    view.add_item(make_card(title, text, colour=colour))
    return view


async def send_card(interaction: discord.Interaction[Any], view: CooldownLayout) -> None:
    """Reply with a card only the user sees, whether or not the interaction was deferred."""
    if interaction.response.is_done():
        await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=NO_MENTIONS)
    else:
        await interaction.response.send_message(
            view=view, ephemeral=True, allowed_mentions=NO_MENTIONS
        )
