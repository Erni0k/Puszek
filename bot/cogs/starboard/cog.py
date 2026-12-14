"""Starboard: messages with at least ``starboard.threshold`` stars are copied to
``channels.starboard`` and the copy's counter follows the reactions."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING

import discord
from discord.ext import commands
from sqlalchemy import delete, update

from bot.cogs.starboard.logic import (
    Source,
    emoji_matches,
    is_skipped,
    star_content,
    star_count,
    star_embed,
)
from bot.cogs.starboard.models import StarboardEntry
from bot.utils.coalesce import Coalescer

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

NO_MENTIONS = discord.AllowedMentions.none()


class Starboard(commands.Cog):
    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot
        # Reaction events come in bursts; one at a time keeps a message from being
        # posted twice.
        self.lock = asyncio.Lock()
        self.refreshes = Coalescer()

    @property
    def emoji(self) -> str:
        return self.bot.config.starboard.emoji

    # --- events --------------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if emoji_matches(payload.emoji, self.emoji):
            await self.handle(payload.guild_id, payload.channel_id, payload.message_id)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        if emoji_matches(payload.emoji, self.emoji):
            await self.handle(payload.guild_id, payload.channel_id, payload.message_id)

    @commands.Cog.listener()
    async def on_raw_reaction_clear(self, payload: discord.RawReactionClearEvent) -> None:
        await self.handle(payload.guild_id, payload.channel_id, payload.message_id)

    @commands.Cog.listener()
    async def on_raw_reaction_clear_emoji(
        self, payload: discord.RawReactionClearEmojiEvent
    ) -> None:
        if emoji_matches(payload.emoji, self.emoji):
            await self.handle(payload.guild_id, payload.channel_id, payload.message_id)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if not self.bot.modules.is_enabled_for(self) or payload.guild_id != self.bot.home_guild_id:
            return
        async with self.lock:
            async with self.bot.db() as session:
                entry = await session.get(StarboardEntry, payload.message_id)
            if entry is not None:
                await self.remove(entry)

    # --- syncing -------------------------------------------------------------------------

    def board_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        board_id = self.bot.settings_store.get("channels.starboard")
        channel = guild.get_channel(board_id) if board_id else None
        return channel if isinstance(channel, discord.TextChannel) else None

    async def handle(self, guild_id: int | None, channel_id: int, message_id: int) -> None:
        if not self.bot.modules.is_enabled_for(self) or guild_id != self.bot.home_guild_id:
            return
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return
        board = self.board_channel(guild)
        channel = guild.get_channel_or_thread(channel_id)
        if (
            board is None
            or not isinstance(channel, Source)
            or is_skipped(
                channel,
                guild.default_role,
                board.id,
                self.bot.config.starboard.ignored_channels,
            )
        ):
            return
        await self.refreshes.run(message_id, partial(self.refresh, channel, message_id, board))

    async def refresh(self, channel: Source, message_id: int, board: discord.TextChannel) -> None:
        async with self.lock:
            try:
                message = await channel.fetch_message(message_id)
            except discord.NotFound:
                return
            except discord.HTTPException as exc:
                log.info("Could not fetch starred message %s: HTTP %s", message_id, exc.status)
                return
            await self.sync(message, await self.count_stars(message), board)

    async def count_stars(self, message: discord.Message) -> int:
        reaction = next((r for r in message.reactions if emoji_matches(r.emoji, self.emoji)), None)
        if reaction is None:
            return 0
        reactors = [user.id async for user in reaction.users(limit=None)]
        return star_count(reactors, message.author.id)

    async def sync(self, message: discord.Message, stars: int, board: discord.TextChannel) -> None:
        """Post, update or remove the starboard copy of ``message``."""
        async with self.bot.db() as session:
            entry = await session.get(StarboardEntry, message.id)
        reached = stars >= self.bot.settings_store.get("starboard.threshold")
        content = star_content(self.emoji, stars, message.channel.id)
        if entry is None:
            if reached:
                await self.post(message, stars, content, board)
        elif not reached:
            await self.remove(entry)
        elif entry.stars != stars:
            await self.update_count(entry, stars, content)

    async def post(
        self, message: discord.Message, stars: int, content: str, board: discord.TextChannel
    ) -> None:
        copy = await board.send(
            content=content, embed=star_embed(message), allowed_mentions=NO_MENTIONS
        )
        async with self.bot.db() as session, session.begin():
            session.add(
                StarboardEntry(
                    message_id=message.id,
                    guild_id=board.guild.id,
                    channel_id=message.channel.id,
                    author_id=message.author.id,
                    star_channel_id=board.id,
                    star_message_id=copy.id,
                    stars=stars,
                )
            )

    async def update_count(self, entry: StarboardEntry, stars: int, content: str) -> None:
        if not await self.edit_copy(entry, content):
            # The copy or its channel is gone: forget it, the next star posts it again.
            await self.forget(entry)
            return
        async with self.bot.db() as session, session.begin():
            await session.execute(
                update(StarboardEntry)
                .where(StarboardEntry.message_id == entry.message_id)
                .values(stars=stars)
            )

    def copy_of(self, entry: StarboardEntry) -> discord.PartialMessage | None:
        channel = self.bot.get_channel(entry.star_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return None
        return channel.get_partial_message(entry.star_message_id)

    async def edit_copy(self, entry: StarboardEntry, content: str) -> bool:
        """Update the copy's counter. Returns ``False`` if the copy no longer exists."""
        copy = self.copy_of(entry)
        if copy is None:
            return False
        try:
            await copy.edit(content=content)
        except discord.NotFound:
            return False
        return True

    async def remove(self, entry: StarboardEntry) -> None:
        copy = self.copy_of(entry)
        if copy is not None:
            try:
                await copy.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException as exc:
                log.info("Could not delete starboard copy %s: HTTP %s", copy.id, exc.status)
        await self.forget(entry)

    async def forget(self, entry: StarboardEntry) -> None:
        async with self.bot.db() as session, session.begin():
            await session.execute(
                delete(StarboardEntry).where(StarboardEntry.message_id == entry.message_id)
            )


__all__ = ["Starboard"]
