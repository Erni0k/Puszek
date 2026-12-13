"""Pure logic of the suggestions module: statuses, vote counting and the embed."""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass

import discord

from bot.utils.embeds import Colour, make_embed

TITLE_MAX = 100
DETAILS_MAX = 1500
COMMENT_MAX = 1000

VOTE_TEMPLATE = r"puszek:suggestion:(?P<suggestion>[0-9]{1,9}):(?P<vote>up|down)"


class Status(enum.StrEnum):
    OPEN = "open"
    APPROVED = "approved"
    REJECTED = "rejected"
    IN_PROGRESS = "in_progress"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def is_final(self) -> bool:
        """Approved and rejected suggestions take no more votes."""
        return self in (Status.APPROVED, Status.REJECTED)


_LABELS = {
    Status.OPEN: "Open",
    Status.APPROVED: "Approved",
    Status.REJECTED: "Rejected",
    Status.IN_PROGRESS: "In progress",
}

_COLOURS = {
    Status.OPEN: Colour.INFO,
    Status.APPROVED: Colour.SUCCESS,
    Status.REJECTED: Colour.ERROR,
    Status.IN_PROGRESS: Colour.WARNING,
}


@dataclass(frozen=True, slots=True)
class Tally:
    up: int = 0
    down: int = 0

    @property
    def score(self) -> int:
        return self.up - self.down


def vote_change(current: bool | None, upvote: bool) -> bool | None:
    """The member's vote after a click (``True`` = for): clicking the same button again
    removes the vote, the other button switches it."""
    return None if current == upvote else upvote


def tally(votes: Iterable[bool]) -> Tally:
    up = down = 0
    for vote in votes:
        if vote:
            up += 1
        else:
            down += 1
    return Tally(up, down)


def vote_custom_id(suggestion_id: int, upvote: bool) -> str:
    return f"puszek:suggestion:{suggestion_id}:{'up' if upvote else 'down'}"


def thread_name(suggestion_id: int, title: str) -> str:
    return f"#{suggestion_id} {title}"[:100]


def suggestion_embed(
    suggestion_id: int,
    title: str,
    details: str | None,
    *,
    author: str,
    votes: Tally,
    status: Status = Status.OPEN,
    comment: str | None = None,
) -> discord.Embed:
    fields: list[tuple[object, object, bool]] = [
        ("For", str(votes.up), True),
        ("Against", str(votes.down), True),
        ("Status", status.label, True),
    ]
    if comment:
        fields.append(("Comment from the staff", comment, False))
    return make_embed(
        title,
        details,
        colour=_COLOURS[status],
        fields=fields,
        footer=f"Suggestion #{suggestion_id} by {author}",
    )
