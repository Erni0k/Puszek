"""Event announcement buttons.

The buttons are :class:`discord.ui.DynamicItem` instances matched by custom ID, so they
keep working after a restart. A custom ID only says which event the client claims;
every click is checked against the database (event and posted message).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import discord

from bot.cogs.events.logic import CUSTOM_ID_TEMPLATE, Phase, custom_id, phase
from bot.cogs.events.models import EventStatus
from bot.core.cooldowns import CooldownView
from bot.core.errors import ModuleDisabledError, handle_interaction_error

if TYPE_CHECKING:
    from datetime import datetime

    from bot.cogs.events.models import ClubEvent

SIGNUP = "signup"
CHECKIN = "checkin"


class EventView(CooldownView):
    """The view of a posted event. Its items are dynamic, so it is never registered."""

    def __init__(self) -> None:
        super().__init__(timeout=None)


def build_event_view(event: ClubEvent, now: datetime) -> EventView:
    """Sign up stays open until the end; I'm here is enabled while the event runs."""
    current = phase(event.start_at, event.end_at, now)
    closed = event.status in (EventStatus.ENDED, EventStatus.CANCELLED) or current is Phase.OVER
    view = EventView()
    view.add_item(EventButton(event.id, SIGNUP, disabled=closed))
    view.add_item(EventButton(event.id, CHECKIN, disabled=closed or current is Phase.UPCOMING))
    return view


_LABELS = {
    SIGNUP: ("Sign up", discord.ButtonStyle.success),
    CHECKIN: ("I'm here", discord.ButtonStyle.primary),
}


class EventButton(discord.ui.DynamicItem[discord.ui.Button], template=CUSTOM_ID_TEMPLATE):
    def __init__(self, event_id: int, action: str, *, disabled: bool = False) -> None:
        label, style = _LABELS[action]
        super().__init__(
            discord.ui.Button(
                style=style, label=label, custom_id=custom_id(action, event_id), disabled=disabled
            )
        )
        self.event_id = event_id
        self.action = action

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction[Any],
        item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> EventButton:
        return cls(int(match["event"]), match["action"])

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        """Same checks as a CooldownView (home guild, module enabled, button cooldown) and
        the global error handler, since dynamic items bypass a registered view."""
        try:
            if not await EventView().interaction_check(interaction):
                return
            cog = interaction.client.get_cog("Events")  # type: ignore[attr-defined]
            if cog is None:
                raise ModuleDisabledError("events")
            await cog.handle_click(interaction, self.action, self.event_id)
        except Exception as exc:
            await handle_interaction_error(interaction, exc)
