"""Knowledge base: tags (``/tag``, replaces Carl-bot tags) and resource links."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from bot.cogs.knowledge.logic import (
    CONTENT_MAX,
    TagStore,
    check_content,
    find_category,
    matching_names,
    normalize_tag_name,
)
from bot.core.errors import ModuleDisabledError, UserFacingError, handle_interaction_error
from bot.core.modlog import LogChannel
from bot.core.modules import module_of
from bot.core.permissions import StaffLevel, require_staff, staff_level
from bot.utils.embeds import (
    Trusted,
    bullet_list,
    escape_user_text,
    info_embed,
    success_embed,
    truncate,
)

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

# Tag content is written by staff but may quote anything: it never pings anyone.
NO_MENTIONS = discord.AllowedMentions.none()
MODAL_TIMEOUT_SECONDS = 900

Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _tag_name(raw: str) -> str:
    try:
        return normalize_tag_name(raw)
    except ValueError as exc:
        raise UserFacingError(str(exc)) from None


class TagModal(discord.ui.Modal):
    """Content of a new or edited tag. Only the staff member who opened it can submit."""

    def __init__(self, cog: Knowledge, author_id: int, name: str, current: str | None) -> None:
        super().__init__(
            title=f"{'Edit' if current is not None else 'New'} tag: {name}"[:45],
            timeout=MODAL_TIMEOUT_SECONDS,
        )
        self.cog = cog
        self.author_id = author_id
        self.name = name
        self.editing = current is not None
        self.content: discord.ui.TextInput[TagModal] = discord.ui.TextInput(
            label="Content",
            style=discord.TextStyle.paragraph,
            max_length=CONTENT_MAX,
            default=current,
        )
        self.add_item(self.content)

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        bot = self.cog.bot
        if interaction.guild_id != bot.home_guild_id or interaction.user.id != self.author_id:
            return False
        if not bot.modules.is_enabled_for(self.cog):
            raise ModuleDisabledError(module_of(self.cog))
        # The staff level may have changed while the modal was open.
        member = interaction.user
        if (
            not isinstance(member, discord.Member)
            or staff_level(member, bot.config.roles) < StaffLevel.MODERATOR
        ):
            raise UserFacingError("You need the moderator staff level to change tags.")
        return True

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        try:
            content = check_content(self.content.value)
        except ValueError as exc:
            raise UserFacingError(str(exc)) from None
        if self.editing:
            await self.cog.edit_tag(interaction, self.name, content)
        else:
            await self.cog.add_tag(interaction, self.name, content)

    async def on_error(self, interaction: discord.Interaction[Any], error: Exception) -> None:
        await handle_interaction_error(interaction, error)


class Knowledge(commands.Cog):
    tags = app_commands.Group(name="tags", description="Manage tags", guild_only=True)

    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock
        self.store = TagStore(bot.db)

    async def tag_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=name, value=name)
            for name in matching_names(await self.store.names(), current)
        ]

    # --- /tag --------------------------------------------------------------------------

    @app_commands.command(name="tag", description="Show a tag")
    @app_commands.describe(name="Tag name")
    @app_commands.autocomplete(name=tag_autocomplete)
    @app_commands.guild_only()
    async def tag(
        self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 32]
    ) -> None:
        tag_name = _tag_name(name)
        content = await self.store.use(tag_name)
        if content is None:
            similar = matching_names(await self.store.names(), tag_name[:3], limit=5)
            hint = f" Similar: {', '.join(similar)}." if similar else ""
            raise UserFacingError(f"There is no tag named `{tag_name}`.{hint}")
        await interaction.response.send_message(content, allowed_mentions=NO_MENTIONS)

    # --- /tags -------------------------------------------------------------------------

    @tags.command(name="list", description="List all tags")
    async def list_tags(self, interaction: discord.Interaction) -> None:
        names = sorted(await self.store.names())
        description = (
            Trusted(truncate(", ".join(f"`{n}`" for n in names), 4000))
            if names
            else "There are no tags yet."
        )
        await interaction.response.send_message(
            embed=info_embed(f"Tags ({len(names)})", description), ephemeral=True
        )

    @tags.command(name="add", description="Create a tag")
    @app_commands.describe(name="Letters a-z, digits, - and _")
    @require_staff(StaffLevel.MODERATOR)
    async def add(
        self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 32]
    ) -> None:
        tag_name = _tag_name(name)
        if tag_name in await self.store.names():
            raise UserFacingError(f"A tag named `{tag_name}` already exists. Use /tags edit.")
        await interaction.response.send_modal(TagModal(self, interaction.user.id, tag_name, None))

    @tags.command(name="edit", description="Change a tag's content")
    @app_commands.autocomplete(name=tag_autocomplete)
    @require_staff(StaffLevel.MODERATOR)
    async def edit(
        self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 32]
    ) -> None:
        tag_name = _tag_name(name)
        tag = await self.store.get(tag_name)
        if tag is None:
            raise UserFacingError(f"There is no tag named `{tag_name}`.")
        await interaction.response.send_modal(
            TagModal(self, interaction.user.id, tag_name, tag.content)
        )

    @tags.command(name="delete", description="Delete a tag")
    @app_commands.autocomplete(name=tag_autocomplete)
    @require_staff(StaffLevel.MODERATOR)
    async def delete(
        self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 32]
    ) -> None:
        tag_name = _tag_name(name)
        try:
            content = await self.store.delete(tag_name)
        except ValueError as exc:
            raise UserFacingError(str(exc)) from None
        await interaction.response.send_message(
            embed=success_embed("Tag deleted", Trusted(f"`{tag_name}`")), ephemeral=True
        )
        await self.log_change(interaction.user, "Tag deleted", tag_name, content)

    async def add_tag(self, interaction: discord.Interaction[Any], name: str, content: str) -> None:
        try:
            await self.store.add(name, content, interaction.user.id)
        except ValueError as exc:
            raise UserFacingError(str(exc)) from None
        await interaction.response.send_message(
            embed=success_embed("Tag created", Trusted(f"Show it with `/tag {name}`.")),
            ephemeral=True,
        )
        await self.log_change(interaction.user, "Tag created", name, content)

    async def edit_tag(
        self, interaction: discord.Interaction[Any], name: str, content: str
    ) -> None:
        try:
            await self.store.edit(name, content, interaction.user.id, self.clock())
        except ValueError as exc:
            raise UserFacingError(str(exc)) from None
        await interaction.response.send_message(
            embed=success_embed("Tag updated", Trusted(f"`{name}`")), ephemeral=True
        )
        await self.log_change(interaction.user, "Tag updated", name, content)

    async def log_change(
        self, actor: discord.abc.User, title: str, name: str, content: str
    ) -> None:
        await self.bot.modlog.send(
            LogChannel.MOD,
            title=title,
            fields=[
                ("Tag", name, True),
                ("By", Trusted(actor.mention), True),
                ("Content", content),
            ],
            user=actor,
        )

    # --- /resources --------------------------------------------------------------------

    async def category_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        current = current.casefold()
        return [
            app_commands.Choice(name=c.name, value=c.name)
            for c in self.bot.config.knowledge.resources
            if current in c.name.casefold()
        ][:25]

    @app_commands.command(name="resources", description="Links to learning materials")
    @app_commands.describe(category="Leave empty to list the categories")
    @app_commands.autocomplete(category=category_autocomplete)
    @app_commands.guild_only()
    async def resources(
        self,
        interaction: discord.Interaction,
        category: app_commands.Range[str, 1, 50] | None = None,
    ) -> None:
        categories = self.bot.config.knowledge.resources
        if not categories:
            raise UserFacingError("No resources are configured yet.")
        found = find_category(categories, category) if category else None
        if found is None:
            names = bullet_list([c.name for c in categories])
            title = "Unknown category" if category else "Resource categories"
            await interaction.response.send_message(
                embed=info_embed(title, Trusted(f"Pick one with `/resources`:\n{names}")),
                ephemeral=True,
            )
            return
        lines = []
        for link in found.links:
            # escape_markdown leaves brackets alone; they would end the masked link
            title = escape_user_text(link.title).replace("[", r"\[").replace("]", r"\]")
            line = f"- [{title}]({link.url})"
            if link.description:
                line += f" - {escape_user_text(link.description)}"
            lines.append(line)
        await interaction.response.send_message(
            embed=info_embed(found.name, Trusted("\n".join(lines))),
            allowed_mentions=NO_MENTIONS,
        )
