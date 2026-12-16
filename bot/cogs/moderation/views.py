"""Cards and buttons shown to moderators: action results, cases and history."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import discord

from bot.cogs.moderation.service import (
    ACTION_COLOURS,
    ACTION_HEADLINES,
    ACTION_ICONS,
    ACTION_LABELS,
    NOTE_LIMIT,
    REASON_LIMIT,
    Action,
    ActionResult,
    HistoryPage,
    ModerationService,
    case_title,
    duration_text,
    mention_with_name,
    timestamp,
)
from bot.core.cooldowns import CooldownLayout, ModuleModal
from bot.core.errors import UserFacingError
from bot.core.permissions import StaffCheck, StaffLevel
from bot.utils.cards import NO_MENTIONS, labelled, make_card, send_card, small
from bot.utils.embeds import Colour, Trusted, escape_user_text, truncate

if TYPE_CHECKING:
    from bot.cogs.moderation.models import ModCase

# An ephemeral message can be edited for 15 minutes after the last click.
VIEW_TIMEOUT_SECONDS = 14 * 60
HISTORY_REASON_LIMIT = 80

IS_MODERATOR = StaffCheck(StaffLevel.MODERATOR)
Callback = Callable[[discord.Interaction[Any]], Awaitable[None]]


@dataclass(frozen=True)
class Subject:
    """The user a card is about, who may have left the server."""

    id: int
    name: str
    avatar_url: str | None = None

    @classmethod
    def of_user(cls, user: discord.abc.User) -> Subject:
        return cls(user.id, str(user), user.display_avatar.url)

    @classmethod
    def of_case(cls, case: ModCase, user: discord.abc.User | None) -> Subject:
        avatar_url = user.display_avatar.url if user is not None else None
        return cls(case.user_id, case.user_name, avatar_url)


# --- text --------------------------------------------------------------------------------


def result_notes(result: ActionResult) -> list[str]:
    """What the moderator should know besides the action itself."""
    notes = []
    if result.dm_sent is False:
        notes.append("✉️ The user could not be notified by DM.")
    if result.escalation is not None:
        escalation = result.escalation.case
        notes.append(f"⏫ Escalation: {escalation.action} applied (case #{escalation.id}).")
    elif result.escalation_error:
        notes.append(f"⏫ Escalation failed: {result.escalation_error}")
    return notes


def case_card(
    case: ModCase, subject: Subject, *, title: str | None = None, notes: Sequence[str] = ()
) -> discord.ui.Container[Any]:
    """A case. ``title`` is for the result of an action; ``/case view`` shows the number
    and whether the DM was delivered instead."""
    action = Action(case.action)
    details = [labelled("Note" if action is Action.NOTE else "Reason", case.reason)]
    duration = duration_text(case)
    if duration is not None:
        details.append(labelled("Duration", duration))

    automatic = " (automatic)" if case.automatic else ""
    footer: list[object] = list(notes)
    if title is None and case.dm_sent is not None:
        footer.append("✉️ DM delivered" if case.dm_sent else "✉️ DM could not be delivered")
    number = f"Case #{case.id} · " if title is not None else ""
    footer.append(
        Trusted(f"{number}<@{case.moderator_id}>{automatic} · {timestamp(case.created_at)}")
    )
    if case.edited_at is not None and case.edited_by is not None:
        footer.append(Trusted(f"Edited by <@{case.edited_by}> {timestamp(case.edited_at, 'R')}"))
    return make_card(
        f"{ACTION_ICONS[action]} {title or case_title(case)}",
        mention_with_name(subject.id, subject.name),
        Trusted("\n".join(details)),
        small(*footer),
        colour=ACTION_COLOURS[action],
        thumbnail=subject.avatar_url,
    )


def history_line(case: ModCase) -> str:
    """One case of /history: action, number and date, then a shortened reason."""
    action = Action(case.action)
    reason = escape_user_text(truncate(case.reason.replace("\n", " "), HISTORY_REASON_LIMIT))
    head = f"{ACTION_ICONS[action]} **{ACTION_LABELS[action]}** · #{case.id}"
    return f"{head} · {timestamp(case.created_at, 'd')}\n-# {reason}"


def history_card(subject: Subject, page: HistoryPage) -> discord.ui.Container[Any]:
    who = mention_with_name(subject.id, subject.name)
    if not page.cases:
        return make_card("Moderation history", who, "No cases.", thumbnail=subject.avatar_url)
    totals = " · ".join(
        f"{ACTION_LABELS[action]}: {page.counts[action]}"
        for action in Action
        if action in page.counts
    )
    footer = [f"Warnings in the last {page.window_days} days: {page.recent_warns}"]
    if page.pages > 1:
        footer.append(f"Page {page.number} of {page.pages}")
    footer.append("Use /case view for the full reason.")
    return make_card(
        "Moderation history",
        Trusted(f"{who}\n{totals}"),
        Trusted("\n".join(history_line(case) for case in page.cases)),
        small(*footer),
        colour=Colour.WARNING if page.recent_warns else Colour.INFO,
        thumbnail=subject.avatar_url,
    )


# --- views -------------------------------------------------------------------------------


def make_button(label: str, callback: Callback, *, disabled: bool = False) -> discord.ui.Button:
    button: discord.ui.Button[Any] = discord.ui.Button(label=label, disabled=disabled)
    button.callback = callback  # type: ignore[method-assign]
    return button


class ModerationView(CooldownLayout):
    """A card with buttons. Every click checks the staff level again, since it can be taken
    away while the card is open."""

    def __init__(self, service: ModerationService, subject: Subject) -> None:
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.service = service
        self.subject = subject

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        return await super().interaction_check(interaction) and await IS_MODERATOR(interaction)


class CaseView(ModerationView):
    def __init__(
        self,
        service: ModerationService,
        case: ModCase,
        subject: Subject,
        *,
        title: str | None = None,
        notes: Sequence[str] = (),
    ) -> None:
        super().__init__(service, subject)
        self.case = case
        self.title = title
        self.notes = notes
        is_note = case.action == Action.NOTE
        card = case_card(case, subject, title=title, notes=notes)
        card.add_item(
            discord.ui.ActionRow(
                make_button("Edit note" if is_note else "Edit reason", self.edit_reason),
                make_button("History", self.show_history),
            )
        )
        self.add_item(card)

    async def edit_reason(self, interaction: discord.Interaction[Any]) -> None:
        # Someone else may have edited the case since the card was sent.
        case = await self.service.get_case(self.case.id)
        if case is None:
            raise UserFacingError(f"Case #{self.case.id} does not exist.")
        await interaction.response.send_modal(ReasonModal(self, case))

    async def show_history(self, interaction: discord.Interaction[Any]) -> None:
        page = await self.service.history_page(self.subject.id)
        await send_card(interaction, HistoryView(self.service, self.subject, page))

    def updated(self, case: ModCase) -> CaseView:
        return CaseView(self.service, case, self.subject, title=self.title, notes=self.notes)


def result_view(
    service: ModerationService, result: ActionResult, user: discord.abc.User
) -> CaseView:
    """The confirmation sent to the moderator after an action."""
    return CaseView(
        service,
        result.case,
        Subject.of_user(user),
        title=ACTION_HEADLINES[Action(result.case.action)],
        notes=result_notes(result),
    )


class ReasonModal(ModuleModal):
    """The form behind "Edit reason"; does the same as ``/case edit``."""

    def __init__(self, view: CaseView, case: ModCase) -> None:
        super().__init__(title=f"Edit case #{case.id}", timeout=VIEW_TIMEOUT_SECONDS)
        self.view = view
        is_note = case.action == Action.NOTE
        self.reason: discord.ui.TextInput[ReasonModal] = discord.ui.TextInput(
            label="Note" if is_note else "Reason",
            style=discord.TextStyle.paragraph,
            default=case.reason,
            max_length=NOTE_LIMIT if is_note else REASON_LIMIT,
        )
        self.add_item(self.reason)

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        return await super().interaction_check(interaction) and await IS_MODERATOR(interaction)

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        guild, actor = interaction.guild, interaction.user
        if guild is None or not isinstance(actor, discord.Member):
            raise UserFacingError("This can only be used on the server.")
        reason = self.reason.value.strip()
        if not reason:
            raise UserFacingError("The reason cannot be empty.")
        await interaction.response.defer()
        case = await self.view.service.edit_reason(guild, actor, self.view.case.id, reason)
        await interaction.edit_original_response(
            view=self.view.updated(case), allowed_mentions=NO_MENTIONS
        )


class HistoryView(ModerationView):
    def __init__(self, service: ModerationService, subject: Subject, page: HistoryPage) -> None:
        super().__init__(service, subject)
        self.page = page
        card = history_card(subject, page)
        if page.pages > 1:
            card.add_item(
                discord.ui.ActionRow(
                    make_button("Newer", self.newer, disabled=page.number == 1),
                    make_button("Older", self.older, disabled=page.number == page.pages),
                )
            )
        self.add_item(card)

    async def newer(self, interaction: discord.Interaction[Any]) -> None:
        await self._turn(interaction, self.page.number - 1)

    async def older(self, interaction: discord.Interaction[Any]) -> None:
        await self._turn(interaction, self.page.number + 1)

    async def _turn(self, interaction: discord.Interaction[Any], number: int) -> None:
        page = await self.service.history_page(self.subject.id, number)
        await interaction.response.edit_message(
            view=HistoryView(self.service, self.subject, page), allowed_mentions=NO_MENTIONS
        )
