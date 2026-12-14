"""ModLog: the single way modules post to the log channels in the config."""

from __future__ import annotations

import enum
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

import discord

from bot.core.cooldowns import CooldownBucket
from bot.utils.embeds import Colour, Field, Trusted, make_embed, truncate

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

NO_MENTIONS = discord.AllowedMentions.none()
ERROR_POSTS_PER_MINUTE = 10


class LogChannel(enum.StrEnum):
    """Log channels; the value is the key under ``channels`` in the config."""

    MOD = "mod_log"
    MESSAGE = "message_log"
    MEMBER = "member_log"
    SERVER = "server_log"
    BOT_ERRORS = "bot_errors"


class ModLog:
    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot
        self._error_posts = CooldownBucket(ERROR_POSTS_PER_MINUTE, 60)

    def channel_for(self, kind: LogChannel) -> discord.abc.Messageable | None:
        channel_id = self.bot.settings_store.get(f"channels.{kind.value}")
        if channel_id is None:
            return None
        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel | discord.Thread):
            return None
        if channel.guild.id != self.bot.home_guild_id:
            return None
        return channel

    async def send(
        self,
        kind: LogChannel,
        *,
        title: object,
        description: object | None = None,
        fields: Iterable[Field] = (),
        colour: discord.Colour = Colour.LOG,
        user: discord.abc.User | None = None,
        footer: object | None = None,
        file: discord.File | None = None,
    ) -> discord.Message | None:
        """Post a log embed to the channel for ``kind``.

        All text is escaped (markdown and mentions) unless wrapped in ``Trusted``; pass
        user-supplied content (message text, nicknames, reasons) as plain strings.
        ``user`` adds the user's name and ID to the embed; ``file`` is attached to the
        message. Returns ``None`` when the
        channel is not configured or sending fails; logging never raises.
        """
        channel = self.channel_for(kind)
        if channel is None:
            return None
        if kind is LogChannel.BOT_ERRORS and self._error_posts.hit(kind):
            return None  # a flood of errors stays in the process log only
        embed = make_embed(title, description, colour=colour, fields=fields, footer=footer)
        if user is not None:
            # Author names render as plain text, so they only need truncating.
            embed.set_author(
                name=truncate(f"{user} ({user.id})", 256),
                icon_url=user.display_avatar.url,
            )
        try:
            if file is None:
                return await channel.send(embed=embed, allowed_mentions=NO_MENTIONS)
            return await channel.send(embed=embed, file=file, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Could not send to %s: HTTP %s", kind.value, exc.status)
            return None


__all__ = ["LogChannel", "ModLog", "Trusted"]
