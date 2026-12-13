"""Pure logic of the starboard: counting stars, thresholds and skipped channels."""

from __future__ import annotations

import enum
from collections.abc import Iterable
from typing import Any

import discord

from bot.utils.embeds import Colour, Trusted, escape_mentions, make_embed


class Action(enum.Enum):
    NONE = "none"
    POST = "post"
    UPDATE = "update"
    REMOVE = "remove"


def star_count(reactor_ids: Iterable[int], author_id: int) -> int:
    """Members who starred the message; the author's own star does not count."""
    return len(set(reactor_ids) - {author_id})


def starboard_action(stars: int, threshold: int, posted: bool) -> Action:
    if stars >= threshold:
        return Action.UPDATE if posted else Action.POST
    return Action.REMOVE if posted else Action.NONE


def emoji_matches(emoji: discord.PartialEmoji | discord.Emoji | str, configured: str) -> bool:
    return str(emoji) == configured


def channel_ids(channel: Any) -> set[int]:
    """The channel's ID plus its parent channel (threads) and category IDs."""
    ids = {channel.id}
    parent = getattr(channel, "parent", None)
    for source in (channel, parent):
        for attr in ("parent_id", "category_id"):
            value = getattr(source, attr, None)
            if isinstance(value, int):
                ids.add(value)
    return ids


def is_private(channel: Any, everyone: discord.Role) -> bool:
    """Private threads and channels that ``@everyone`` cannot see. NSFW channels count
    as private too, so their content never lands on the starboard."""
    if isinstance(channel, discord.Thread):
        if channel.type is discord.ChannelType.private_thread:
            return True
        channel = channel.parent
        if channel is None:
            return True
    if getattr(channel, "nsfw", False):
        return True
    return not channel.permissions_for(everyone).view_channel


def is_skipped(channel: Any, everyone: discord.Role, board_id: int, ignored: Iterable[int]) -> bool:
    ids = channel_ids(channel)
    return board_id in ids or not ids.isdisjoint(ignored) or is_private(channel, everyone)


def star_content(emoji: str, stars: int, channel_id: int) -> str:
    return f"{emoji} **{stars}** <#{channel_id}>"


def star_embed(message: discord.Message) -> discord.Embed:
    content = Trusted(escape_mentions(message.content)) if message.content else None
    embed = make_embed(
        None,
        content,
        colour=Colour.WARNING,
        fields=[("Original", Trusted(f"[Jump to message]({message.jump_url})"), False)],
        timestamp=False,
    )
    embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
    image = next(
        (a for a in message.attachments if (a.content_type or "").startswith("image/")), None
    )
    if image is not None:
        embed.set_image(url=image.url)
    embed.timestamp = message.created_at
    return embed
