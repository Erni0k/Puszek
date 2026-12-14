"""Suggestion box: /suggest with a form, for/against buttons, a discussion thread and
status changes by moderators."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import delete, select, update

from bot.cogs.automod import get_automod
from bot.cogs.suggestions.logic import (
    COMMENT_MAX,
    DETAILS_MAX,
    TITLE_MAX,
    VOTE_TEMPLATE,
    Status,
    Tally,
    suggestion_embed,
    tally,
    thread_name,
    vote_change,
    vote_custom_id,
)
from bot.cogs.suggestions.models import Suggestion, SuggestionVote
from bot.core.clicks import click_transaction
from bot.core.cooldowns import CooldownView, ModuleModal, user_cooldown
from bot.core.errors import ModuleDisabledError, UserFacingError, handle_interaction_error
from bot.core.modlog import LogChannel
from bot.core.permissions import StaffLevel, require_staff
from bot.utils.embeds import Trusted, info_embed, success_embed

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

NO_MENTIONS = discord.AllowedMentions.none()
MODAL_TIMEOUT_SECONDS = 900
THREAD_ARCHIVE_MINUTES = 10080
POST_PERMISSIONS = discord.Permissions(
    view_channel=True,
    send_messages=True,
    embed_links=True,
    create_public_threads=True,
    send_messages_in_threads=True,
)

Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _member(interaction: discord.Interaction[Any]) -> discord.Member:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.user


# --- UI ----------------------------------------------------------------------------------


class SuggestionModal(ModuleModal):
    def __init__(self, cog: Suggestions) -> None:
        super().__init__(title="New suggestion", timeout=MODAL_TIMEOUT_SECONDS)
        self.cog = cog
        self.title_input: discord.ui.TextInput[SuggestionModal] = discord.ui.TextInput(
            label="Suggestion", max_length=TITLE_MAX
        )
        self.details_input: discord.ui.TextInput[SuggestionModal] = discord.ui.TextInput(
            label="Details (optional)",
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=DETAILS_MAX,
        )
        self.add_item(self.title_input)
        self.add_item(self.details_input)

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        title = self.title_input.value.strip()
        if not title:
            raise UserFacingError("The suggestion cannot be empty.")
        details = self.details_input.value.strip() or None
        await self.cog.post_suggestion(interaction, title, details)


class SuggestionView(CooldownView):
    """The view of a posted suggestion. Its buttons are dynamic, so it is never
    registered."""

    def __init__(self) -> None:
        super().__init__(timeout=None)


def build_vote_view(suggestion_id: int, *, disabled: bool = False) -> SuggestionView:
    view = SuggestionView()
    view.add_item(VoteButton(suggestion_id, True, disabled=disabled))
    view.add_item(VoteButton(suggestion_id, False, disabled=disabled))
    return view


class VoteButton(discord.ui.DynamicItem[discord.ui.Button], template=VOTE_TEMPLATE):
    def __init__(self, suggestion_id: int, upvote: bool, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                style=discord.ButtonStyle.success if upvote else discord.ButtonStyle.danger,
                label="For" if upvote else "Against",
                emoji="👍" if upvote else "👎",
                custom_id=vote_custom_id(suggestion_id, upvote),
                disabled=disabled,
            )
        )
        self.suggestion_id = suggestion_id
        self.upvote = upvote

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction[Any],
        item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> VoteButton:
        return cls(int(match["suggestion"]), match["vote"] == "up")

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        """Same checks as a CooldownView and the global error handler, since dynamic items
        bypass a registered view."""
        try:
            if not await SuggestionView().interaction_check(interaction):
                return
            cog = interaction.client.get_cog("Suggestions")  # type: ignore[attr-defined]
            if cog is None:
                raise ModuleDisabledError("suggestions")
            await cog.vote(interaction, self.suggestion_id, self.upvote)
        except Exception as exc:
            await handle_interaction_error(interaction, exc)


# --- cog ---------------------------------------------------------------------------------


class Suggestions(commands.Cog):
    suggestion_group = app_commands.Group(
        name="suggestion",
        description="Manage suggestions",
        guild_only=True,
        default_permissions=discord.Permissions(manage_messages=True),
    )

    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(VoteButton)

    async def cog_unload(self) -> None:
        self.bot.remove_dynamic_items(VoteButton)

    def suggestion_channel(self, guild: discord.Guild) -> discord.TextChannel:
        channel_id = self.bot.settings_store.get("channels.suggestions")
        channel = guild.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, discord.TextChannel):
            raise UserFacingError("Suggestions are not set up on this server.")
        if not channel.permissions_for(guild.me).is_superset(POST_PERMISSIONS):
            raise UserFacingError(
                f"The bot needs View Channel, Send Messages, Embed Links, Create Public "
                f"Threads and Send Messages in Threads in {channel.mention}."
            )
        return channel

    # --- /suggest ------------------------------------------------------------------------

    @app_commands.command(name="suggest", description="Send a suggestion to the server")
    @app_commands.guild_only()
    @user_cooldown(3, 3600)
    async def suggest(self, interaction: discord.Interaction) -> None:
        member = _member(interaction)
        self.suggestion_channel(member.guild)
        await interaction.response.send_modal(SuggestionModal(self))

    async def post_suggestion(
        self, interaction: discord.Interaction[Any], title: str, details: str | None
    ) -> None:
        member = _member(interaction)
        channel = self.suggestion_channel(member.guild)
        await interaction.response.defer(ephemeral=True)
        if automod := get_automod(self.bot):
            await automod.ensure_postable(f"{title}\n{details or ''}")
        async with self.bot.db() as session, session.begin():
            row = Suggestion(
                guild_id=member.guild.id,
                channel_id=channel.id,
                author_id=member.id,
                author_name=member.display_name[:100],
                title=title,
                details=details,
                status=Status.OPEN,
                status_comment=None,
            )
            session.add(row)
        try:
            message = await channel.send(
                embed=suggestion_embed(row, Tally()),
                view=build_vote_view(row.id),
                allowed_mentions=NO_MENTIONS,
            )
        except Exception:
            # Nothing was posted: drop the row so no number points at a missing message.
            async with self.bot.db() as session, session.begin():
                await session.execute(delete(Suggestion).where(Suggestion.id == row.id))
            raise
        thread_id = None
        try:
            thread = await message.create_thread(
                name=thread_name(row.id, title), auto_archive_duration=THREAD_ARCHIVE_MINUTES
            )
            thread_id = thread.id
        except discord.HTTPException as exc:
            log.info("Could not create a thread for suggestion %s: HTTP %s", row.id, exc.status)
        async with self.bot.db() as session, session.begin():
            await session.execute(
                update(Suggestion)
                .where(Suggestion.id == row.id)
                .values(message_id=message.id, thread_id=thread_id)
            )
        await interaction.followup.send(
            embed=success_embed(
                "Suggestion sent", Trusted(f"Suggestion `#{row.id}`: {message.jump_url}")
            ),
            ephemeral=True,
        )

    # --- voting --------------------------------------------------------------------------

    async def vote(
        self, interaction: discord.Interaction[Any], suggestion_id: int, upvote: bool
    ) -> None:
        member = _member(interaction)
        async with self.bot.db() as session:
            suggestion = await session.get(Suggestion, suggestion_id)
        if (
            suggestion is None
            or interaction.message is None
            or suggestion.message_id != interaction.message.id
            or suggestion.guild_id != self.bot.home_guild_id
        ):
            raise UserFacingError("This suggestion is no longer active.")
        text = await self.record_vote(suggestion, member.id, upvote)
        await interaction.response.edit_message(embed=await self.build_embed(suggestion))
        await interaction.followup.send(text, ephemeral=True)

    async def record_vote(self, suggestion: Suggestion, user_id: int, upvote: bool) -> str:
        """Store the click. Returns the reply text."""
        if Status(suggestion.status).is_final:
            raise UserFacingError("Voting on this suggestion is closed.")
        async with click_transaction(self.bot.db) as session:
            existing = await session.scalar(
                select(SuggestionVote).where(
                    SuggestionVote.suggestion_id == suggestion.id,
                    SuggestionVote.user_id == user_id,
                )
            )
            new = vote_change(existing.upvote if existing else None, upvote)
            if new is None:
                if existing is not None:
                    await session.delete(existing)
                return "Your vote was removed."
            if existing is None:
                session.add(
                    SuggestionVote(suggestion_id=suggestion.id, user_id=user_id, upvote=new)
                )
            else:
                existing.upvote = new
        return "You voted for this suggestion." if new else "You voted against this suggestion."

    async def count_votes(self, suggestion_id: int) -> Tally:
        async with self.bot.db() as session:
            votes = await session.scalars(
                select(SuggestionVote.upvote).where(SuggestionVote.suggestion_id == suggestion_id)
            )
            return tally(votes)

    async def build_embed(self, suggestion: Suggestion) -> discord.Embed:
        return suggestion_embed(suggestion, await self.count_votes(suggestion.id))

    # --- /suggestion status --------------------------------------------------------------

    @suggestion_group.command(name="status", description="Set the status of a suggestion")
    @app_commands.describe(
        number="Suggestion number (in the footer of the suggestion)",
        status="New status",
        comment="Shown on the suggestion and sent to its author",
    )
    @app_commands.choices(
        status=[
            app_commands.Choice(name=Status.APPROVED.label, value=Status.APPROVED.value),
            app_commands.Choice(name=Status.REJECTED.label, value=Status.REJECTED.value),
            app_commands.Choice(name=Status.IN_PROGRESS.label, value=Status.IN_PROGRESS.value),
        ]
    )
    @require_staff(StaffLevel.MODERATOR)
    async def set_status(
        self,
        interaction: discord.Interaction,
        number: int,
        status: app_commands.Choice[str],
        comment: app_commands.Range[str, 1, COMMENT_MAX] | None = None,
    ) -> None:
        actor = _member(interaction)
        new_status = Status(status.value)
        await interaction.response.defer(ephemeral=True)
        async with self.bot.db() as session, session.begin():
            suggestion = await session.get(Suggestion, number)
            if suggestion is None or suggestion.guild_id != self.bot.home_guild_id:
                raise UserFacingError("There is no suggestion with that number.")
            suggestion.status = new_status
            suggestion.status_comment = comment
            suggestion.status_by = actor.id
            suggestion.status_at = self.clock()
        await self.refresh_message(suggestion)
        await self.post_in_thread(suggestion, actor)
        dm_sent = await self.notify_author(suggestion)
        await self.bot.modlog.send(
            LogChannel.MOD,
            title="Suggestion status changed",
            description=f"Suggestion #{suggestion.id}: {suggestion.title}",
            fields=[("Status", new_status.label, True), ("Comment", comment or "-", False)],
            user=actor,
        )
        note = "The author got a DM." if dm_sent else "The author could not be sent a DM."
        await interaction.followup.send(
            embed=success_embed(
                "Status changed", f"Suggestion #{suggestion.id} is now {new_status.label}. {note}"
            ),
            ephemeral=True,
        )

    async def refresh_message(self, suggestion: Suggestion) -> None:
        channel = self.bot.get_channel(suggestion.channel_id)
        if suggestion.message_id is None or not isinstance(channel, discord.TextChannel):
            return
        message = channel.get_partial_message(suggestion.message_id)
        try:
            await message.edit(
                embed=await self.build_embed(suggestion),
                view=build_vote_view(suggestion.id, disabled=Status(suggestion.status).is_final),
            )
        except discord.HTTPException as exc:
            log.info("Could not update suggestion %s: HTTP %s", suggestion.id, exc.status)

    async def post_in_thread(self, suggestion: Suggestion, actor: discord.Member) -> None:
        thread = self.bot.get_channel(suggestion.thread_id) if suggestion.thread_id else None
        if not isinstance(thread, discord.Thread):
            return
        embed = info_embed(
            f"Status: {Status(suggestion.status).label}",
            suggestion.status_comment,
            footer=f"Set by {actor.display_name}",
        )
        try:
            await thread.send(embed=embed, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException as exc:
            log.info("Could not post in suggestion thread %s: HTTP %s", thread.id, exc.status)

    async def notify_author(self, suggestion: Suggestion) -> bool:
        """DM the author about the new status. Returns whether the DM was delivered."""
        status = Status(suggestion.status)
        comment = suggestion.status_comment
        fields = [("Comment", comment, False)] if comment else []
        embed = info_embed(
            f"Your suggestion is now: {status.label}",
            suggestion.title,
            fields=fields,
            footer=f"Suggestion #{suggestion.id}",
        )
        try:
            user = self.bot.get_user(suggestion.author_id) or await self.bot.fetch_user(
                suggestion.author_id
            )
            await user.send(embed=embed, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            return False
        return True


__all__ = ["Suggestions", "VoteButton", "build_vote_view"]
