"""Matching channels against the channel and category IDs in the config."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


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
