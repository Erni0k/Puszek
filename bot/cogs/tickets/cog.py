"""Support tickets in private threads or channels, and anonymous violation reports."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import delete, func, select, update

from bot.cogs.tickets.logic import (
    ANONYMOUS_CUSTOM_ID,
    CLAIM_CUSTOM_ID,
    CLOSE_CUSTOM_ID,
    TicketCategory,
    reporter_hash,
    ticket_title,
)
from bot.cogs.tickets.models import AnonymousReport
from bot.cogs.tickets.service import NO_MENTIONS, Clock, TicketPlace, TicketService
from bot.core.cooldowns import CooldownView, ModuleModal
from bot.core.errors import UserFacingError, report_error
from bot.core.permissions import StaffLevel, require_staff
from bot.utils.embeds import (
    Colour,
    Trusted,
    info_embed,
    make_embed,
    success_embed,
    warning_embed,
)

if TYPE_CHECKING:
    from bot.cogs.tickets.models import Ticket
    from bot.config import TicketsConfig
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
MODAL_TIMEOUT_SECONDS = 900
PURGE_INTERVAL_HOURS = 6


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _context(interaction: discord.Interaction[Any]) -> tuple[discord.Guild, discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.guild, interaction.user


# --- UI ----------------------------------------------------------------------------------


class TicketModal(ModuleModal):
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

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        text = self.text.value.strip()
        if not text:
            raise UserFacingError("The text cannot be empty.")
        await self.submit(interaction, text)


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
        self.service = TicketService(bot, clock)
        self.report_lock = asyncio.Lock()

    async def cog_load(self) -> None:
        self.bot.add_view(PanelView(self))
        self.bot.add_view(ControlsView(self))
        self.purge_task.start()

    async def cog_unload(self) -> None:
        self.purge_task.cancel()

    @property
    def cfg(self) -> TicketsConfig:
        return self.bot.config.tickets

    @tasks.loop(hours=PURGE_INTERVAL_HOURS)
    async def purge_task(self) -> None:
        try:
            deleted = await self.service.purge_transcripts()
        except Exception as exc:
            # Report and keep the loop running; an exception would stop it for good.
            await report_error(self.bot, exc, "ticket transcript retention task")
            return
        if deleted:
            log.info("Deleted %d ticket transcripts past retention", deleted)

    @purge_task.before_loop
    async def before_purge(self) -> None:
        await self.bot.wait_until_ready()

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

    # --- tickets -------------------------------------------------------------------------

    async def start_ticket(
        self, interaction: discord.Interaction[Any], category: TicketCategory
    ) -> None:
        guild, member = _context(interaction)
        await self.service.ensure_can_open(guild, member.id, category)

        async def submit(modal_interaction: discord.Interaction[Any], text: str) -> None:
            await self.open_ticket(modal_interaction, category, text)

        await interaction.response.send_modal(
            TicketModal(self, category.label, "Describe your matter", submit)
        )

    async def open_ticket(
        self, interaction: discord.Interaction[Any], category: TicketCategory, description: str
    ) -> Ticket:
        guild, author = _context(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket, place = await self.service.open(guild, author, category)
        await place.send(
            content=author.mention,
            embed=make_embed(
                ticket_title(ticket.id, category),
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

    async def claim(self, interaction: discord.Interaction[Any]) -> None:
        _, member = _context(interaction)
        await self.service.claim(member, interaction.channel_id)
        await interaction.response.send_message(
            embed=info_embed("Ticket claimed", Trusted(f"{member.mention} takes care of it.")),
            allowed_mentions=NO_MENTIONS,
        )

    async def request_close(self, interaction: discord.Interaction[Any]) -> None:
        _, member = _context(interaction)
        await self.service.check_close(member, interaction.channel_id)
        await interaction.response.send_modal(
            TicketModal(self, "Close the ticket", "Reason", self.close, max_length=500)
        )

    async def close(self, interaction: discord.Interaction[Any], reason: str) -> None:
        guild, member = _context(interaction)
        place = interaction.channel
        if not isinstance(place, TicketPlace):
            raise UserFacingError("This ticket is already closed.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        closed = await self.service.close(guild, member, place, reason)
        note = "" if closed.archived else " The transcript is saved in the database only."
        await interaction.followup.send(
            embed=success_embed("Ticket closed", f"Ticket #{closed.ticket.id} was closed.{note}"),
            ephemeral=True,
        )
        # Retired last: a deleted channel could no longer show the reply above.
        if not await self.service.retire(place, member, reason):
            kind, verb = (
                ("thread", "lock") if isinstance(place, discord.Thread) else ("channel", "delete")
            )
            await interaction.followup.send(
                embed=warning_embed(
                    f"Ticket {kind} left open",
                    f"The ticket is closed, but the bot could not {verb} this {kind}. "
                    f"Please {verb} it by hand.",
                ),
                ephemeral=True,
            )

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
        await interaction.response.defer(ephemeral=True, thinking=True)
        # The lock keeps two reports of one person from both passing the limit check.
        async with self.report_lock:
            report_id = await self._add_report_within_limit(guild.id, digest, now, since)
        if report_id is None:
            raise UserFacingError(
                f"You can send at most {self.cfg.anonymous_limit} anonymous reports "
                f"per {self.cfg.anonymous_window_hours} h. Please open a ticket instead."
            )
        try:
            message = await channel.send(
                embed=make_embed(
                    f"Anonymous report #{report_id}",
                    content,
                    colour=Colour.WARNING,
                    footer="Sent through the ticket panel. The author is not known.",
                ),
                allowed_mentions=NO_MENTIONS,
            )
        except discord.HTTPException:
            async with self.bot.db() as session, session.begin():
                await session.execute(
                    delete(AnonymousReport).where(AnonymousReport.id == report_id)
                )
            raise UserFacingError("The report could not be sent. Please try again.") from None
        async with self.bot.db() as session, session.begin():
            await session.execute(
                update(AnonymousReport)
                .where(AnonymousReport.id == report_id)
                .values(message_id=message.id)
            )
        await interaction.followup.send(
            embed=success_embed("Report sent", "The board got your report without your name."),
            ephemeral=True,
        )

    async def _add_report_within_limit(
        self, guild_id: int, digest: str, now: datetime, since: datetime
    ) -> int | None:
        """Record a report unless the reporter is over the limit. Returns its ID."""
        async with self.bot.db() as session, session.begin():
            count = await session.scalar(
                select(func.count())
                .select_from(AnonymousReport)
                .where(
                    AnonymousReport.guild_id == guild_id,
                    AnonymousReport.reporter_hash == digest,
                    AnonymousReport.created_at >= since,
                )
            )
            if (count or 0) >= self.cfg.anonymous_limit:
                return None
            row = AnonymousReport(guild_id=guild_id, reporter_hash=digest, created_at=now)
            session.add(row)
        return row.id


__all__ = ["ControlsView", "PanelView", "Tickets"]
