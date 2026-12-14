"""Self-role panels with buttons or select menus (replaces Carl-bot reaction roles)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Literal

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import func, select

from bot.cogs.roles.models import RolePanel, RolePanelEntry
from bot.cogs.roles.panels import (
    MAX_ENTRIES,
    RoleButton,
    RoleSelect,
    build_panel_view,
    describe_changes,
    panel_embed,
    parse_select_values,
    toggle_plan,
    validate_emoji,
    validate_panel_name,
)
from bot.core.cooldowns import CooldownBucket
from bot.core.errors import CooldownActiveError, UserFacingError
from bot.core.permissions import (
    StaffLevel,
    bot_role_problem,
    require_staff,
    reserved_role_ids,
    role_assignment_problem,
)
from bot.utils.embeds import Trusted, info_embed, success_embed

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

MAX_PANELS = 50
POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
AUDIT_REASON = "Role panel"


def _context(interaction: discord.Interaction[Any]) -> tuple[discord.Guild, discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.guild, interaction.user


class Roles(commands.Cog):
    roles_group = app_commands.Group(
        name="roles",
        description="Self-role panels",
        guild_only=True,
        default_permissions=discord.Permissions(manage_roles=True),
    )
    panel_group = app_commands.Group(
        name="panel", description="Create and post role panels", parent=roles_group
    )

    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot
        cfg = bot.config.cooldowns
        self.toggle_cooldown = CooldownBucket(cfg.role_toggle_rate, cfg.role_toggle_per_seconds)

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(RoleButton, RoleSelect)

    async def cog_unload(self) -> None:
        self.bot.remove_dynamic_items(RoleButton, RoleSelect)

    # --- database helpers ----------------------------------------------------------------

    async def get_panel(self, guild_id: int, name: str) -> RolePanel:
        async with self.bot.db() as session:
            panel = await session.scalar(
                select(RolePanel).where(
                    RolePanel.guild_id == guild_id, RolePanel.name == name.strip().lower()
                )
            )
        if panel is None:
            raise UserFacingError("There is no role panel with that name.")
        return panel

    async def panel_for_message(self, panel_id: int, message_id: int) -> RolePanel | None:
        """The panel ``panel_id`` if it is the one posted in ``message_id``."""
        async with self.bot.db() as session:
            panel = await session.get(RolePanel, panel_id)
        if panel is None or panel.message_id != message_id:
            return None
        if panel.guild_id != self.bot.home_guild_id:
            return None
        return panel

    async def refresh_message(self, panel: RolePanel) -> bool:
        """Edit the posted message to match the panel. False if it cannot be edited."""
        if panel.channel_id is None or panel.message_id is None:
            return True
        channel = self.bot.get_channel(panel.channel_id)
        if not isinstance(channel, discord.TextChannel):
            return False
        try:
            await channel.get_partial_message(panel.message_id).edit(
                embed=panel_embed(panel), view=build_panel_view(panel)
            )
        except discord.HTTPException as exc:
            log.info("Could not refresh role panel %s: HTTP %s", panel.id, exc.status)
            return False
        return True

    # --- clicks --------------------------------------------------------------------------

    async def toggle(
        self, interaction: discord.Interaction[Any], panel_id: int, chosen: list[str] | int
    ) -> None:
        """Handle a panel click. ``chosen`` is a button's role ID or a select's values."""
        guild, member = _context(interaction)
        retry_after = self.toggle_cooldown.hit(member.id)
        if retry_after:
            raise CooldownActiveError(retry_after)
        if interaction.message is None:
            raise UserFacingError("This role panel is no longer active.")

        panel = await self.panel_for_message(panel_id, interaction.message.id)
        if panel is None:
            raise UserFacingError("This role panel is no longer active.")
        panel_roles = [entry.role_id for entry in panel.entries]
        if isinstance(chosen, int):
            if chosen not in panel_roles:
                raise UserFacingError("This role is no longer on the panel.")
            role_ids = [chosen]
        else:
            role_ids = parse_select_values(chosen, panel_roles)
        if not role_ids:
            raise UserFacingError("Pick at least one role.")

        me = guild.me
        if not me.guild_permissions.manage_roles:
            raise UserFacingError("The bot is missing the Manage Roles permission.")
        reserved = reserved_role_ids(self.bot)
        for role_id in role_ids:
            role = guild.get_role(role_id)
            if role is None:
                raise UserFacingError("This role no longer exists. Please tell the staff.")
            if bot_role_problem(role, me, reserved):
                raise UserFacingError(
                    "This role cannot be self-assigned anymore. Please tell the staff."
                )

        add_ids, remove_ids = toggle_plan(
            (role.id for role in member.roles), role_ids, panel_roles, exclusive=panel.exclusive
        )
        add = [r for r in (guild.get_role(i) for i in add_ids) if r is not None]
        # Other panel roles removed on an exclusive panel get the same check.
        remove = [
            r
            for r in (guild.get_role(i) for i in remove_ids)
            if r is not None and bot_role_problem(r, me, reserved) is None
        ]
        if add:
            await member.add_roles(*add, reason=AUDIT_REASON)
        if remove:
            await member.remove_roles(*remove, reason=AUDIT_REASON)
        await interaction.response.send_message(
            embed=success_embed("Roles updated", Trusted(describe_changes(add, remove))),
            ephemeral=True,
        )

    # --- commands ------------------------------------------------------------------------

    async def panel_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        async with self.bot.db() as session:
            names = (
                await session.scalars(
                    select(RolePanel.name)
                    .where(RolePanel.guild_id == self.bot.home_guild_id)
                    .where(RolePanel.name.contains(current.lower()[:32], autoescape=True))
                    .order_by(RolePanel.name)
                    .limit(25)
                )
            ).all()
        return [app_commands.Choice(name=name, value=name) for name in names]

    @panel_group.command(name="create", description="Create a role panel")
    @app_commands.describe(
        name="Short name used in commands, e.g. year",
        title="Title shown on the panel",
        description="Text shown on the panel (default: the list of roles)",
        style="Buttons or a select menu",
        exclusive="Members can have only one role of this panel",
    )
    @require_staff(StaffLevel.ADMIN)
    async def create(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 32],
        title: app_commands.Range[str, 1, 256],
        description: app_commands.Range[str, 1, 2000] | None = None,
        style: Literal["buttons", "select"] = "buttons",
        exclusive: bool = False,
    ) -> None:
        guild, actor = _context(interaction)
        name = validate_panel_name(name)
        async with self.bot.db() as session, session.begin():
            count = await session.scalar(
                select(func.count()).select_from(RolePanel).where(RolePanel.guild_id == guild.id)
            )
            if (count or 0) >= MAX_PANELS:
                raise UserFacingError(f"There can be at most {MAX_PANELS} role panels.")
            exists = await session.scalar(
                select(RolePanel.id).where(RolePanel.guild_id == guild.id, RolePanel.name == name)
            )
            if exists is not None:
                raise UserFacingError("A role panel with that name already exists.")
            session.add(
                RolePanel(
                    guild_id=guild.id,
                    name=name,
                    title=title,
                    description=description,
                    style=style,
                    exclusive=exclusive,
                    created_by=actor.id,
                )
            )
        await interaction.response.send_message(
            embed=success_embed(
                "Panel created",
                Trusted(f"Add roles with `/roles panel add panel:{name}`, then post it."),
            ),
            ephemeral=True,
        )

    @panel_group.command(name="add", description="Add a role to a panel")
    @app_commands.describe(
        panel="Panel name",
        role="Role to add",
        label="Button or option text (default: the role name)",
        emoji="Emoji shown next to it",
        description="Extra text under the option (select menus only)",
    )
    @app_commands.autocomplete(panel=panel_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def add(
        self,
        interaction: discord.Interaction,
        panel: app_commands.Range[str, 1, 32],
        role: discord.Role,
        label: app_commands.Range[str, 1, 80] | None = None,
        emoji: app_commands.Range[str, 1, 64] | None = None,
        description: app_commands.Range[str, 1, 100] | None = None,
    ) -> None:
        guild, actor = _context(interaction)
        problem = role_assignment_problem(role, actor, guild.me, reserved_role_ids(self.bot))
        if problem:
            raise UserFacingError(problem)
        emoji = validate_emoji(emoji)
        found = await self.get_panel(guild.id, panel)
        async with self.bot.db() as session, session.begin():
            row = await session.get(RolePanel, found.id)
            if row is None:
                raise UserFacingError("There is no role panel with that name.")
            if any(entry.role_id == role.id for entry in row.entries):
                raise UserFacingError("That role is already on the panel.")
            if len(row.entries) >= MAX_ENTRIES:
                raise UserFacingError(f"A panel can have at most {MAX_ENTRIES} roles.")
            row.entries.append(
                RolePanelEntry(
                    role_id=role.id,
                    label=label or role.name[:80],
                    emoji=emoji,
                    description=description,
                    position=max((e.position for e in row.entries), default=-1) + 1,
                )
            )
        await self.finish_edit(interaction, found.id, f"Added {role.mention} to the panel.")

    @panel_group.command(name="remove", description="Remove a role from a panel")
    @app_commands.describe(panel="Panel name", role="Role to remove")
    @app_commands.autocomplete(panel=panel_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def remove(
        self,
        interaction: discord.Interaction,
        panel: app_commands.Range[str, 1, 32],
        role: discord.Role,
    ) -> None:
        guild, _ = _context(interaction)
        found = await self.get_panel(guild.id, panel)
        async with self.bot.db() as session, session.begin():
            row = await session.get(RolePanel, found.id)
            entry = next((e for e in row.entries if e.role_id == role.id), None) if row else None
            if row is None or entry is None:
                raise UserFacingError("That role is not on the panel.")
            row.entries.remove(entry)
        await self.finish_edit(interaction, found.id, f"Removed {role.mention} from the panel.")

    async def finish_edit(self, interaction: discord.Interaction, panel_id: int, text: str) -> None:
        async with self.bot.db() as session:
            panel = await session.get(RolePanel, panel_id)
        if panel is not None and panel.entries and not await self.refresh_message(panel):
            text += "\nThe posted panel could not be updated; post it again."
        elif panel is not None and not panel.entries and panel.message_id is not None:
            text += "\nThe panel has no roles left; the posted message was not changed."
        await interaction.response.send_message(
            embed=success_embed("Panel updated", Trusted(text)), ephemeral=True
        )

    @panel_group.command(name="post", description="Post a panel (moves it if already posted)")
    @app_commands.describe(panel="Panel name", channel="Channel (default: this one)")
    @app_commands.autocomplete(panel=panel_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def post(
        self,
        interaction: discord.Interaction,
        panel: app_commands.Range[str, 1, 32],
        channel: discord.TextChannel | None = None,
    ) -> None:
        guild, _ = _context(interaction)
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel) or target.guild.id != guild.id:
            raise UserFacingError("Pick a text channel on this server.")
        if not target.permissions_for(guild.me).is_superset(POST_PERMISSIONS):
            raise UserFacingError(
                "The bot needs View Channel, Send Messages and Embed Links in that channel."
            )
        found = await self.get_panel(guild.id, panel)
        if not found.entries:
            raise UserFacingError("Add at least one role before posting the panel.")
        await interaction.response.defer(ephemeral=True)
        try:
            message = await target.send(embed=panel_embed(found), view=build_panel_view(found))
        except discord.HTTPException as exc:
            log.info("Could not post role panel %s: HTTP %s", found.id, exc.status)
            raise UserFacingError(
                "The panel could not be posted. Check that the emojis are usable by the bot."
            ) from None
        old_channel, old_message = found.channel_id, found.message_id
        async with self.bot.db() as session, session.begin():
            row = await session.get(RolePanel, found.id)
            if row is not None:
                row.channel_id = target.id
                row.message_id = message.id
        await self.delete_message(old_channel, old_message)
        await interaction.followup.send(
            embed=success_embed("Panel posted", Trusted(message.jump_url)), ephemeral=True
        )

    async def delete_message(self, channel_id: int | None, message_id: int | None) -> None:
        if channel_id is None or message_id is None:
            return
        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            await channel.get_partial_message(message_id).delete()
        except discord.HTTPException:
            log.debug("Old role panel message %s was already gone", message_id)

    @panel_group.command(name="list", description="List role panels")
    @require_staff(StaffLevel.ADMIN)
    async def list_(self, interaction: discord.Interaction) -> None:
        guild, _ = _context(interaction)
        async with self.bot.db() as session:
            panels = (
                await session.scalars(
                    select(RolePanel).where(RolePanel.guild_id == guild.id).order_by(RolePanel.name)
                )
            ).all()
        lines = []
        for panel in panels:
            where = (
                f"https://discord.com/channels/{guild.id}/{panel.channel_id}/{panel.message_id}"
                if panel.message_id
                else "not posted"
            )
            lines.append(f"`{panel.name}` ({panel.style}, {len(panel.entries)} roles): {where}")
        await interaction.response.send_message(
            embed=info_embed("Role panels", Trusted("\n".join(lines) or "No panels yet.")),
            ephemeral=True,
        )

    @panel_group.command(name="delete", description="Delete a panel and its posted message")
    @app_commands.describe(panel="Panel name")
    @app_commands.autocomplete(panel=panel_autocomplete)
    @require_staff(StaffLevel.ADMIN)
    async def delete(
        self, interaction: discord.Interaction, panel: app_commands.Range[str, 1, 32]
    ) -> None:
        guild, _ = _context(interaction)
        found = await self.get_panel(guild.id, panel)
        async with self.bot.db() as session, session.begin():
            row = await session.get(RolePanel, found.id)
            if row is not None:
                await session.delete(row)
        await self.delete_message(found.channel_id, found.message_id)
        await interaction.response.send_message(
            embed=success_embed("Panel deleted", f"Deleted the panel {found.name}."),
            ephemeral=True,
        )
