"""Support tickets in private threads or channels, and anonymous violation reports."""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from bot.cogs.tickets.logic import (
    ANONYMOUS_CUSTOM_ID,
    CLAIM_CUSTOM_ID,
    CLOSE_CUSTOM_ID,
    TicketCategory,
    TranscriptHeader,
    format_transcript,
    person,
    reporter_hash,
    thread_members,
    ticket_name,
    ticket_overwrites,
    transcript_message,
)
from bot.cogs.tickets.models import AnonymousReport, Ticket
from bot.core.cooldowns import CooldownView
from bot.core.errors import ModuleDisabledError, UserFacingError, handle_interaction_error
from bot.core.modules import module_of
from bot.core.permissions import StaffLevel, require_staff, staff_level
from bot.utils.embeds import Colour, Trusted, info_embed, make_embed, success_embed

if TYPE_CHECKING:
    from bot.config import TicketsConfig
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

Clock = Callable[[], datetime]
TicketPlace = discord.Thread | discord.TextChannel
POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
ARCHIVE_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True, attach_files=True
)
NO_MENTIONS = discord.AllowedMentions.none()
AUDIT_REASON = "Ticket"
MODAL_TIMEOUT_SECONDS = 900


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _context(interaction: discord.Interaction[Any]) -> tuple[discord.Guild, discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.guild, interaction.user


# --- UI ----------------------------------------------------------------------------------


class TicketModal(discord.ui.Modal):
    """A one-field form. ``submit`` gets the interaction and the entered text."""

    def __init__(
        self,
        cog: Tickets,
        title: str,
        label: str,
        submit: Callable[[discord.Interaction[Any], str], Any],
        *,
        max_length: int = 2000,
    ) -> None:
        super().__init__(title=title, timeout=MODAL_TIMEOUT_SECONDS)
        self.cog = cog
        self.submit = submit
        self.text: discord.ui.TextInput[TicketModal] = discord.ui.TextInput(
            label=label, style=discord.TextStyle.paragraph, max_length=max_length
        )
        self.add_item(self.text)

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        if interaction.guild_id != self.cog.bot.home_guild_id:
            return False
        if not self.cog.bot.modules.is_enabled_for(self.cog):
            raise ModuleDisabledError(module_of(self.cog))
        return True

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        text = self.text.value.strip()
        if not text:
            raise UserFacingError("The text cannot be empty.")
        await self.submit(interaction, text)

    async def on_error(self, interaction: discord.Interaction[Any], error: Exception) -> None:
        await handle_interaction_error(interaction, error)


class PanelView(CooldownView):
    """The persistent panel: one button per category and one for anonymous reports."""

    def __init__(self, cog: Tickets) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        for category in TicketCategory:
            button: discord.ui.Button[PanelView] = discord.ui.Button(
                label=category.label,
                style=discord.ButtonStyle.primary,
                custom_id=category.custom_id,
            )
            button.callback = self._opener(category)
            self.add_item(button)
        anonymous: discord.ui.Button[PanelView] = discord.ui.Button(
            label="Report anonymously",
            style=discord.ButtonStyle.secondary,
            custom_id=ANONYMOUS_CUSTOM_ID,
        )
        anonymous.callback = self.cog.start_anonymous
        self.add_item(anonymous)

    def _opener(self, category: TicketCategory) -> Callable[[discord.Interaction[Any]], Any]:
        async def callback(interaction: discord.Interaction[Any]) -> None:
            await self.cog.start_ticket(interaction, category)

        return callback


class ControlsView(CooldownView):
    """Persistent Claim and Close buttons in every ticket. The ticket is looked up by the
    channel the button was pressed in."""

    def __init__(self, cog: Tickets) -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.primary, custom_id=CLAIM_CUSTOM_ID)
    async def claim_button(
        self, interaction: discord.Interaction[Any], button: discord.ui.Button[ControlsView]
    ) -> None:
        await self.cog.claim(interaction)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id=CLOSE_CUSTOM_ID)
    async def close_button(
        self, interaction: discord.Interaction[Any], button: discord.ui.Button[ControlsView]
    ) -> None:
        await self.cog.request_close(interaction)


# --- cog ---------------------------------------------------------------------------------


class Tickets(commands.Cog):
    tickets_group = app_commands.Group(
        name="tickets",
        description="Support tickets",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )
    panel_group = app_commands.Group(
        name="panel", description="The ticket panel", parent=tickets_group
    )

    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock
        self.report_lock = asyncio.Lock()

    async def cog_load(self) -> None:
        self.bot.add_view(PanelView(self))
        self.bot.add_view(ControlsView(self))

    @property
    def cfg(self) -> TicketsConfig:
        return self.bot.config.tickets

    def board_roles(self, guild: discord.Guild) -> list[discord.Role]:
        roles = (guild.get_role(role_id) for role_id in self.bot.config.roles.board)
        return [role for role in roles if role is not None]

    def is_board(self, member: discord.Member) -> bool:
        return staff_level(member, self.bot.config.roles) >= StaffLevel.ADMIN

    # --- /tickets panel post -------------------------------------------------------------

    @panel_group.command(name="post", description="Post the ticket panel")
    @app_commands.describe(channel="Channel (default: this one)")
    @require_staff(StaffLevel.ADMIN)
    async def panel_post(
        self, interaction: discord.Interaction, channel: discord.TextChannel | None = None
    ) -> None:
        guild, _ = _context(interaction)
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel) or target.guild.id != guild.id:
            raise UserFacingError("Pick a text channel on this server.")
        if not target.permissions_for(guild.me).is_superset(POST_PERMISSIONS):
            raise UserFacingError(
                f"The bot needs View Channel, Send Messages and Embed Links in {target.mention}."
            )
        message = await target.send(
            embed=info_embed(self.cfg.panel_title, self.cfg.panel_text, timestamp=False),
            view=PanelView(self),
            allowed_mentions=NO_MENTIONS,
        )
        await interaction.response.send_message(
            embed=success_embed("Ticket panel posted", Trusted(message.jump_url)), ephemeral=True
        )

    # --- opening -------------------------------------------------------------------------

    async def open_ticket_for(
        self, guild_id: int, author_id: int, category: TicketCategory
    ) -> Ticket | None:
        async with self.bot.db() as session:
            return await session.scalar(
                select(Ticket).where(
                    Ticket.guild_id == guild_id,
                    Ticket.author_id == author_id,
                    Ticket.category == category.value,
                    Ticket.closed_at.is_(None),
                )
            )

    def ticket_parent(self, guild: discord.Guild) -> discord.TextChannel | discord.CategoryChannel:
        """Where tickets are created. Raises when the module is not configured."""
        if self.cfg.mode == "thread":
            parent = guild.get_channel(self.cfg.parent_channel or 0)
            if isinstance(parent, discord.TextChannel):
                return parent
        else:
            category = guild.get_channel(self.cfg.category or 0)
            if isinstance(category, discord.CategoryChannel):
                return category
        raise UserFacingError("Tickets are not set up yet. Please contact the board.")

    async def ensure_no_open_ticket(
        self, guild: discord.Guild, author_id: int, category: TicketCategory
    ) -> None:
        existing = await self.open_ticket_for(guild.id, author_id, category)
        if existing is not None:
            where = f" <#{existing.channel_id}>" if existing.channel_id else ""
            raise UserFacingError(
                f"You already have an open ticket in this category{where}. "
                "Close it before opening a new one."
            )

    async def start_ticket(
        self, interaction: discord.Interaction[Any], category: TicketCategory
    ) -> None:
        guild, member = _context(interaction)
        self.ticket_parent(guild)
        await self.ensure_no_open_ticket(guild, member.id, category)

        async def submit(modal_interaction: discord.Interaction[Any], text: str) -> None:
            await self.open_ticket(modal_interaction, category, text)

        await interaction.response.send_modal(
            TicketModal(self, category.label, "Describe your matter", submit)
        )

    async def open_ticket(
        self, interaction: discord.Interaction[Any], category: TicketCategory, description: str
    ) -> Ticket:
        guild, author = _context(interaction)
        parent = self.ticket_parent(guild)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            async with self.bot.db() as session, session.begin():
                ticket = Ticket(
                    guild_id=guild.id,
                    category=category.value,
                    author_id=author.id,
                    opened_at=self.clock(),
                )
                session.add(ticket)
        except IntegrityError:
            await self.ensure_no_open_ticket(guild, author.id, category)
            raise
        try:
            place = await self.create_place(guild, parent, ticket, category, author)
        except discord.HTTPException as exc:
            async with self.bot.db() as session, session.begin():
                await session.execute(delete(Ticket).where(Ticket.id == ticket.id))
            log.warning("Could not create ticket %s: HTTP %s", ticket.id, exc.status)
            raise UserFacingError(
                "The ticket could not be created. Please contact the board."
            ) from None
        async with self.bot.db() as session, session.begin():
            await session.execute(
                update(Ticket).where(Ticket.id == ticket.id).values(channel_id=place.id)
            )
        ticket.channel_id = place.id
        await place.send(
            content=author.mention,
            embed=make_embed(
                f"Ticket #{ticket.id}: {category.label}",
                description,
                fields=[("Author", Trusted(author.mention), True)],
                footer="The board will reply here. Close the ticket when your matter is solved.",
            ),
            view=ControlsView(self),
            allowed_mentions=discord.AllowedMentions(users=[author], roles=False, everyone=False),
        )
        await interaction.followup.send(
            embed=success_embed("Ticket opened", Trusted(f"Your ticket: {place.mention}")),
            ephemeral=True,
        )
        return ticket

    async def create_place(
        self,
        guild: discord.Guild,
        parent: discord.TextChannel | discord.CategoryChannel,
        ticket: Ticket,
        category: TicketCategory,
        author: discord.Member,
    ) -> TicketPlace:
        name = ticket_name(ticket.id, category)
        board = self.board_roles(guild)
        if isinstance(parent, discord.CategoryChannel):
            return await guild.create_text_channel(
                name,
                category=parent,
                overwrites=ticket_overwrites(guild.default_role, author, board, guild.me),
                reason=AUDIT_REASON,
            )
        thread = await parent.create_thread(
            name=name,
            type=discord.ChannelType.private_thread,
            invitable=False,
            reason=AUDIT_REASON,
        )
        for member in thread_members(author, board):
            try:
                await thread.add_user(member)
            except discord.HTTPException as exc:
                log.info("Could not add a member to ticket %s: HTTP %s", ticket.id, exc.status)
        return thread

    # --- claim and close -----------------------------------------------------------------

    async def ticket_in(self, interaction: discord.Interaction[Any]) -> Ticket:
        """The open ticket of the channel the interaction came from."""
        async with self.bot.db() as session:
            ticket = await session.scalar(
                select(Ticket).where(
                    Ticket.guild_id == self.bot.home_guild_id,
                    Ticket.channel_id == interaction.channel_id,
                    Ticket.closed_at.is_(None),
                )
            )
        if ticket is None:
            raise UserFacingError("This ticket is already closed.")
        return ticket

    async def claim(self, interaction: discord.Interaction[Any]) -> None:
        _, member = _context(interaction)
        if not self.is_board(member):
            raise UserFacingError("Only the board can claim tickets.")
        ticket = await self.ticket_in(interaction)
        async with self.bot.db() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket.id, Ticket.claimed_by.is_(None))
                .values(claimed_by=member.id)
            )
        if not result.rowcount:
            async with self.bot.db() as session:
                claimer = await session.scalar(
                    select(Ticket.claimed_by).where(Ticket.id == ticket.id)
                )
            by = f" by <@{claimer}>" if claimer else ""
            raise UserFacingError(f"This ticket was already claimed{by}.")
        await interaction.response.send_message(
            embed=info_embed("Ticket claimed", Trusted(f"{member.mention} takes care of it.")),
            allowed_mentions=NO_MENTIONS,
        )

    def ensure_can_close(self, member: discord.Member, ticket: Ticket) -> None:
        if member.id != ticket.author_id and not self.is_board(member):
            raise UserFacingError("Only the author and the board can close this ticket.")

    async def request_close(self, interaction: discord.Interaction[Any]) -> None:
        _, member = _context(interaction)
        ticket = await self.ticket_in(interaction)
        self.ensure_can_close(member, ticket)
        await interaction.response.send_modal(
            TicketModal(self, "Close the ticket", "Reason", self.close, max_length=500)
        )

    async def close(self, interaction: discord.Interaction[Any], reason: str) -> None:
        guild, member = _context(interaction)
        place = interaction.channel
        if not isinstance(place, TicketPlace):
            raise UserFacingError("This ticket is already closed.")
        ticket = await self.ticket_in(interaction)
        self.ensure_can_close(member, ticket)
        await interaction.response.defer(ephemeral=True, thinking=True)
        closed_at = self.clock()
        async with self.bot.db() as session, session.begin():
            result = await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket.id, Ticket.closed_at.is_(None))
                .values(closed_at=closed_at, closed_by=member.id, close_reason=reason)
            )
        if not result.rowcount:
            raise UserFacingError("This ticket is already closed.")

        transcript = await self.transcript(guild, place, ticket, member, closed_at, reason)
        async with self.bot.db() as session, session.begin():
            await session.execute(
                update(Ticket).where(Ticket.id == ticket.id).values(transcript=transcript)
            )
        archived = await self.archive(guild, ticket, member, reason, transcript)
        note = "" if archived else " The transcript is saved in the database only."
        await interaction.followup.send(
            embed=success_embed("Ticket closed", f"Ticket #{ticket.id} was closed.{note}"),
            ephemeral=True,
        )
        await self.retire(place, member, reason)

    async def transcript(
        self,
        guild: discord.Guild,
        place: TicketPlace,
        ticket: Ticket,
        closer: discord.Member,
        closed_at: datetime,
        reason: str,
    ) -> str:
        limit = self.cfg.transcript_message_limit
        unreadable = False
        try:
            messages = [
                transcript_message(message)
                async for message in place.history(limit=limit, oldest_first=True)
            ]
        except discord.HTTPException as exc:
            # The ticket is already closed: keep going so the place is still retired.
            log.warning("Could not read ticket %s history: HTTP %s", ticket.id, exc.status)
            messages, unreadable = [], True

        def name_of(user_id: int | None) -> str:
            member = guild.get_member(user_id) if user_id is not None else None
            return person(member.name if member else None, user_id)

        header = TranscriptHeader(
            ticket_id=ticket.id,
            category=TicketCategory(ticket.category),
            author=name_of(ticket.author_id),
            opened_at=ticket.opened_at,
            closed_at=closed_at,
            closed_by=person(closer.name, closer.id),
            reason=reason,
            claimed_by=name_of(ticket.claimed_by) if ticket.claimed_by else None,
        )
        return format_transcript(
            header,
            messages,
            self.bot.config.tz,
            truncated=len(messages) >= limit,
            unreadable=unreadable,
        )

    async def archive(
        self,
        guild: discord.Guild,
        ticket: Ticket,
        closer: discord.Member,
        reason: str,
        transcript: str,
    ) -> bool:
        """Post the transcript to the archive channel. False if that was not possible."""
        channel = guild.get_channel(self.cfg.archive_channel or 0)
        if not isinstance(channel, discord.TextChannel) or not channel.permissions_for(
            guild.me
        ).is_superset(ARCHIVE_PERMISSIONS):
            return False
        category = TicketCategory(ticket.category)
        file = discord.File(
            io.BytesIO(transcript.encode("utf-8")), filename=f"ticket-{ticket.id}.txt"
        )
        try:
            await channel.send(
                embed=make_embed(
                    f"Ticket #{ticket.id}: {category.label}",
                    fields=[
                        ("Author", Trusted(f"<@{ticket.author_id}>"), True),
                        ("Closed by", Trusted(closer.mention), True),
                        ("Reason", reason, False),
                    ],
                    colour=Colour.LOG,
                ),
                file=file,
                allowed_mentions=NO_MENTIONS,
            )
        except discord.HTTPException as exc:
            log.warning("Could not archive ticket %s: HTTP %s", ticket.id, exc.status)
            return False
        return True

    async def retire(self, place: TicketPlace, closer: discord.Member, reason: str) -> None:
        """Lock and archive a ticket thread, or delete a ticket channel."""
        try:
            if isinstance(place, discord.Thread):
                await place.send(
                    embed=info_embed(
                        "Ticket closed",
                        Trusted(f"Closed by {closer.mention}."),
                        fields=[("Reason", reason, False)],
                    ),
                    allowed_mentions=NO_MENTIONS,
                )
                await place.edit(archived=True, locked=True, reason=AUDIT_REASON)
            else:
                await place.delete(reason=AUDIT_REASON)
        except discord.HTTPException as exc:
            log.warning("Could not retire ticket channel %s: HTTP %s", place.id, exc.status)

    # --- anonymous reports ---------------------------------------------------------------

    def report_target(self, guild: discord.Guild) -> tuple[discord.TextChannel, str]:
        """The reports channel and the hash salt. Raises when either is missing."""
        channel = guild.get_channel(self.cfg.reports_channel or 0)
        salt = self.bot.settings.ticket_hash_salt
        if (
            salt is None
            or not isinstance(channel, discord.TextChannel)
            or not channel.permissions_for(guild.me).is_superset(POST_PERMISSIONS)
        ):
            raise UserFacingError("Anonymous reports are not available. Please open a ticket.")
        return channel, salt.get_secret_value()

    async def start_anonymous(self, interaction: discord.Interaction[Any]) -> None:
        guild, _ = _context(interaction)
        self.report_target(guild)
        await interaction.response.send_modal(
            TicketModal(self, "Anonymous report", "What happened? (no author is sent)", self.report)
        )

    async def report(self, interaction: discord.Interaction[Any], content: str) -> None:
        """Forward an anonymous report to the board. The author is never posted or logged;
        only a salted hash is stored to enforce the per-person limit."""
        guild, member = _context(interaction)
        channel, salt = self.report_target(guild)
        digest = reporter_hash(salt, guild.id, member.id)
        now = self.clock()
        since = now - timedelta(hours=self.cfg.anonymous_window_hours)
        # Reports queue on the lock, so answer Discord before waiting on it.
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.report_lock:
            async with self.bot.db() as session:
                count = await session.scalar(
                    select(func.count())
                    .select_from(AnonymousReport)
                    .where(
                        AnonymousReport.guild_id == guild.id,
                        AnonymousReport.reporter_hash == digest,
                        AnonymousReport.created_at >= since,
                    )
                )
            if (count or 0) >= self.cfg.anonymous_limit:
                raise UserFacingError(
                    f"You can send at most {self.cfg.anonymous_limit} anonymous reports "
                    f"per {self.cfg.anonymous_window_hours} h. Please open a ticket instead."
                )
            async with self.bot.db() as session, session.begin():
                row = AnonymousReport(guild_id=guild.id, reporter_hash=digest, created_at=now)
                session.add(row)
            try:
                message = await channel.send(
                    embed=make_embed(
                        f"Anonymous report #{row.id}",
                        content,
                        colour=Colour.WARNING,
                        footer="Sent through the ticket panel. The author is not known.",
                    ),
                    allowed_mentions=NO_MENTIONS,
                )
            except discord.HTTPException:
                async with self.bot.db() as session, session.begin():
                    await session.execute(
                        delete(AnonymousReport).where(AnonymousReport.id == row.id)
                    )
                raise UserFacingError("The report could not be sent. Please try again.") from None
            async with self.bot.db() as session, session.begin():
                await session.execute(
                    update(AnonymousReport)
                    .where(AnonymousReport.id == row.id)
                    .values(message_id=message.id)
                )
        await interaction.followup.send(
            embed=success_embed("Report sent", "The board got your report without your name."),
            ephemeral=True,
        )


__all__ = ["ControlsView", "PanelView", "Tickets"]
