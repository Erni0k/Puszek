"""Role panel components and the pure logic behind them.

Panel buttons and select menus are :class:`discord.ui.DynamicItem` instances: they are
matched by custom ID, so they keep working after a restart without registering every
panel. A custom ID only says which panel and role the client claims; every click is
checked against the database (panel, posted message and role) before anything changes.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any, Protocol

import discord

from bot.core.cooldowns import CooldownView
from bot.core.errors import ModuleDisabledError, UserFacingError, handle_interaction_error
from bot.core.permissions import bot_role_problem, role_assignment_problem
from bot.utils.embeds import Trusted, make_embed

if TYPE_CHECKING:
    from bot.cogs.roles.models import RolePanel

MAX_ENTRIES = 25
PANEL_STYLES = ("buttons", "select")
NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")

# Panel IDs are small integers, role IDs are Discord snowflakes.
BUTTON_TEMPLATE = r"puszek:roles:b:(?P<panel>[0-9]{1,9}):(?P<role>[0-9]{15,21})"
SELECT_TEMPLATE = r"puszek:roles:s:(?P<panel>[0-9]{1,9})"
_BUTTON_RE = re.compile(BUTTON_TEMPLATE)
_SELECT_RE = re.compile(SELECT_TEMPLATE)
_ROLE_ID_RE = re.compile(r"^[0-9]{15,21}$")
_CUSTOM_EMOJI_RE = re.compile(r"^<a?:[A-Za-z0-9_]{2,32}:[0-9]{15,21}>$")

RESERVED_ROLE_MESSAGE = "Staff, member and newcomer roles cannot be on a role panel."


# --- custom IDs ------------------------------------------------------------------------


def button_custom_id(panel_id: int, role_id: int) -> str:
    return f"puszek:roles:b:{panel_id}:{role_id}"


def select_custom_id(panel_id: int) -> str:
    return f"puszek:roles:s:{panel_id}"


def parse_button_custom_id(custom_id: str) -> tuple[int, int] | None:
    """``(panel_id, role_id)`` from a button custom ID, or ``None`` if it is malformed."""
    match = _BUTTON_RE.fullmatch(custom_id)
    if match is None:
        return None
    return int(match["panel"]), int(match["role"])


def parse_select_custom_id(custom_id: str) -> int | None:
    match = _SELECT_RE.fullmatch(custom_id)
    return int(match["panel"]) if match else None


def parse_select_values(values: Iterable[str], allowed: Iterable[int]) -> list[int]:
    """Role IDs chosen in a select menu, checked against the panel's roles in the database.

    Raises :class:`UserFacingError` if any value is not a role of the panel: the client
    sent something the panel never offered.
    """
    allowed_ids = set(allowed)
    result: list[int] = []
    for value in values:
        if not isinstance(value, str) or not _ROLE_ID_RE.fullmatch(value):
            raise UserFacingError("This role panel is out of date.")
        role_id = int(value)
        if role_id not in allowed_ids:
            raise UserFacingError("This role panel is out of date.")
        if role_id not in result:
            result.append(role_id)
    return result


# --- validation ------------------------------------------------------------------------


def validate_panel_name(name: str) -> str:
    name = name.strip().lower()
    if not NAME_RE.fullmatch(name):
        raise UserFacingError("Panel names use 1-32 lowercase letters, digits, - or _.")
    return name


def validate_emoji(text: str | None) -> str | None:
    """A unicode emoji or a custom emoji like ``<:name:id>``; ``None`` for no emoji."""
    if text is None or not text.strip():
        return None
    text = text.strip()
    if _CUSTOM_EMOJI_RE.fullmatch(text):
        return text
    if len(text) <= 8 and not any(ch.isascii() and (ch.isalnum() or ch in "<>:@#") for ch in text):
        return text
    raise UserFacingError("The emoji must be a single emoji or a custom emoji like <:name:id>.")


def panel_role_problem(
    role: discord.Role, actor: discord.Member, bot_member: discord.Member, reserved: set[int]
) -> str | None:
    """Why ``role`` may not be added to a panel by ``actor``, or ``None``.

    Refused: staff, member and newcomer roles, ``@everyone``, managed roles, roles with
    dangerous permissions (Administrator, Manage Server, Manage Roles, Manage Channels,
    Ban, Kick, Manage Webhooks and other elevated ones), roles at or above the bot's or
    the actor's highest role.
    """
    if role.id in reserved:
        return RESERVED_ROLE_MESSAGE
    return role_assignment_problem(role, actor, bot_member)


def click_role_problem(
    role: discord.Role, bot_member: discord.Member, reserved: set[int]
) -> str | None:
    """Checked again on every click: the role or the config may have changed since."""
    if role.id in reserved:
        return RESERVED_ROLE_MESSAGE
    return bot_role_problem(role, bot_member)


def toggle_plan(
    current: Iterable[int], chosen: Sequence[int], panel_roles: Iterable[int], *, exclusive: bool
) -> tuple[list[int], list[int]]:
    """Which roles to add and remove when a member picks ``chosen`` on a panel.

    Each chosen role is toggled. On an exclusive panel only the first chosen role
    counts, and adding it removes the member's other roles from the panel.
    """
    have = set(current)
    if exclusive:
        chosen = list(chosen[:1])
    add = [role_id for role_id in chosen if role_id not in have]
    remove = [role_id for role_id in chosen if role_id in have]
    if exclusive and add:
        remove += [r for r in panel_roles if r in have and r not in add and r not in remove]
    return add, remove


# --- message building ------------------------------------------------------------------


def panel_embed(panel: RolePanel) -> discord.Embed:
    if panel.description:
        description: object = panel.description
    else:
        lines = [
            f"{entry.emoji + ' ' if entry.emoji else ''}<@&{entry.role_id}>"
            for entry in panel.entries
        ]
        description = Trusted("\n".join(lines) or "No roles yet.")
    footer = "Pick one role." if panel.exclusive else "Click again to remove a role."
    return make_embed(panel.title, description, footer=footer, timestamp=False)


class RolePanelView(CooldownView):
    """The view of a posted panel. Its items are dynamic, so it is never registered."""

    def __init__(self) -> None:
        super().__init__(timeout=None)


def build_panel_view(panel: RolePanel) -> RolePanelView:
    view = RolePanelView()
    if panel.style == "select":
        options = [
            discord.SelectOption(
                label=entry.label,
                value=str(entry.role_id),
                emoji=entry.emoji,
                description=entry.description,
            )
            for entry in panel.entries
        ]
        view.add_item(RoleSelect(panel.id, options, exclusive=panel.exclusive))
    else:
        for entry in panel.entries:
            view.add_item(RoleButton(panel.id, entry.role_id, label=entry.label, emoji=entry.emoji))
    return view


# --- dynamic items ---------------------------------------------------------------------


class PanelHandler(Protocol):
    async def toggle(
        self, interaction: discord.Interaction[Any], panel_id: int, chosen: list[str] | int
    ) -> None: ...


async def run_panel_action(
    interaction: discord.Interaction[Any], action: Callable[[PanelHandler], Awaitable[None]]
) -> None:
    """Run a panel click with the same checks and error handling as a CooldownView.

    Dynamic items are not dispatched through a registered view, so the checks of
    :class:`CooldownView` (home guild, module enabled, button cooldown) and the global
    error handler are applied here.
    """
    try:
        if not await RolePanelView().interaction_check(interaction):
            return
        cog = interaction.client.get_cog("Roles")  # type: ignore[attr-defined]
        if cog is None:
            raise ModuleDisabledError("roles")
        await action(cog)
    except Exception as exc:
        await handle_interaction_error(interaction, exc)


class RoleButton(discord.ui.DynamicItem[discord.ui.Button], template=BUTTON_TEMPLATE):
    def __init__(
        self, panel_id: int, role_id: int, *, label: str | None = None, emoji: str | None = None
    ) -> None:
        super().__init__(
            discord.ui.Button(
                style=discord.ButtonStyle.secondary,
                label=label,
                emoji=emoji,
                custom_id=button_custom_id(panel_id, role_id),
            )
        )
        self.panel_id = panel_id
        self.role_id = role_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction[Any],
        item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> RoleButton:
        return cls(int(match["panel"]), int(match["role"]))

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        await run_panel_action(
            interaction, lambda cog: cog.toggle(interaction, self.panel_id, self.role_id)
        )


class RoleSelect(discord.ui.DynamicItem[discord.ui.Select], template=SELECT_TEMPLATE):
    def __init__(
        self,
        panel_id: int,
        options: list[discord.SelectOption] | None = None,
        *,
        exclusive: bool = False,
    ) -> None:
        options = options or [discord.SelectOption(label="-", value="0")]
        super().__init__(
            discord.ui.Select(
                custom_id=select_custom_id(panel_id),
                placeholder="Choose a role" if exclusive else "Choose roles to add or remove",
                min_values=1,
                max_values=1 if exclusive else len(options),
                options=options,
            )
        )
        self.panel_id = panel_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction[Any],
        item: discord.ui.Select,
        match: re.Match[str],
        /,
    ) -> RoleSelect:
        # Options shown to the client are irrelevant: values are checked against the DB.
        return cls(int(match["panel"]), list(item.options) or None)

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        values = [str(value) for value in self.item.values]
        await run_panel_action(
            interaction, lambda cog: cog.toggle(interaction, self.panel_id, values)
        )


def describe_changes(added: Sequence[discord.Role], removed: Sequence[discord.Role]) -> str:
    lines = []
    if added:
        lines.append("Added: " + ", ".join(role.mention for role in added))
    if removed:
        lines.append("Removed: " + ", ".join(role.mention for role in removed))
    return "\n".join(lines) or "Nothing changed."


__all__ = [
    "MAX_ENTRIES",
    "PANEL_STYLES",
    "RoleButton",
    "RolePanelView",
    "RoleSelect",
    "build_panel_view",
    "button_custom_id",
    "click_role_problem",
    "describe_changes",
    "panel_embed",
    "panel_role_problem",
    "parse_button_custom_id",
    "parse_select_custom_id",
    "parse_select_values",
    "select_custom_id",
    "toggle_plan",
    "validate_emoji",
    "validate_panel_name",
]
