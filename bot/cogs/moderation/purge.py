"""What /purge deletes and which channels it refuses."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord

from bot.core.modlog import LogChannel

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

LINK_RE = re.compile(r"https?://\S|discord(?:app)?\.(?:gg|com/invite)/\S", re.IGNORECASE)


@dataclass(frozen=True)
class PurgeFilter:
    user_id: int | None = None
    bots: bool = False
    links: bool = False
    attachments: bool = False

    @property
    def active(self) -> bool:
        return self.user_id is not None or self.bots or self.links or self.attachments

    def matches(self, message: discord.Message) -> bool:
        """Whether ``message`` should be deleted. Pinned messages are always kept."""
        if message.pinned:
            return False
        if self.user_id is not None and message.author.id != self.user_id:
            return False
        if self.bots and not message.author.bot:
            return False
        if self.links and not LINK_RE.search(message.content or ""):
            return False
        return not (self.attachments and not message.attachments)

    def describe(self) -> str:
        parts = []
        if self.user_id is not None:
            parts.append(f"author <@{self.user_id}>")
        if self.bots:
            parts.append("bots")
        if self.links:
            parts.append("links")
        if self.attachments:
            parts.append("attachments")
        return ", ".join(parts) or "none"


def protected_channel_ids(bot: PuszekBot) -> set[int]:
    """Channels that hold the audit trail. /purge refuses them, so staff cannot use the bot
    to delete the record of what they did."""
    settings, tickets = bot.settings_store, bot.config.tickets
    ids = {settings.get(f"channels.{kind.value}") for kind in LogChannel}
    ids |= {settings.get("channels.alerts"), tickets.archive_channel, tickets.reports_channel}
    return {int(i) for i in ids if i is not None}
