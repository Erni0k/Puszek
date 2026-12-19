"""Matching channels against the channel and category IDs in the config."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

# Discord sends channels the bot cannot see with this flag, the name "___hidden___" and a
# made-up overwrite that denies View Channel to @everyone. discord.py does not name it.
CHANNEL_OBFUSCATED = 1 << 17
HIDDEN_CHANNEL_NAME = "___hidden___"


def channel_scope_ids(channel: Any) -> set[int]:
    """The channel, its parent (for threads) and its category."""
    parent = getattr(channel, "parent", None)
    ids = (
        channel.id,
        getattr(channel, "parent_id", None),
        getattr(channel, "category_id", None),
        getattr(parent, "category_id", None),
    )
    return {value for value in ids if isinstance(value, int)}


def in_channels(channel: Any, configured: Iterable[int]) -> bool:
    return not channel_scope_ids(channel).isdisjoint(configured)


def is_obfuscated(channel: Any) -> bool:
    """Discord hid this channel from the bot: its name and permissions are not real."""
    flags = getattr(channel, "flags", None)
    return bool(getattr(flags, "value", 0) & CHANNEL_OBFUSCATED)
