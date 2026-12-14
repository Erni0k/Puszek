"""Pure logic of the tickets module: categories, permissions, hashing and transcripts."""

from __future__ import annotations

import enum
import hashlib
import hmac
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING, Any

import discord

from bot.utils.secrets import redact_secrets

if TYPE_CHECKING:
    from bot.config import TicketsConfig

PANEL_PREFIX = "puszek:tickets:open:"
ANONYMOUS_CUSTOM_ID = "puszek:tickets:anonymous"
CLAIM_CUSTOM_ID = "puszek:tickets:claim"
CLOSE_CUSTOM_ID = "puszek:tickets:close"


class TicketCategory(enum.StrEnum):
    QUESTION = "question"
    VIOLATION = "violation"
    APPEAL = "appeal"
    PROPOSAL = "proposal"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def custom_id(self) -> str:
        return f"{PANEL_PREFIX}{self.value}"


_LABELS = {
    TicketCategory.QUESTION: "Question for the board",
    TicketCategory.VIOLATION: "Report a violation",
    TicketCategory.APPEAL: "Appeal a penalty",
    TicketCategory.PROPOSAL: "Proposal",
}


def ticket_name(ticket_id: int, category: TicketCategory) -> str:
    """Thread or channel name. Holds no user name, so it reveals nothing in the list."""
    return f"{category.value}-{ticket_id:04d}"


def ticket_title(ticket_id: int, category: TicketCategory) -> str:
    return f"Ticket #{ticket_id}: {category.label}"


def is_ticket_place(channel: Any, cfg: TicketsConfig) -> bool:
    """Whether ``channel`` is a ticket thread or channel. Only the author and the board see
    those, so other modules must not copy their content to channels of other staff."""
    if getattr(channel, "type", None) is discord.ChannelType.private_thread:
        return channel.parent_id == cfg.parent_channel
    return cfg.category is not None and getattr(channel, "category_id", None) == cfg.category


# --- access ------------------------------------------------------------------------------

_PARTICIPANT = discord.PermissionOverwrite(
    view_channel=True,
    send_messages=True,
    read_message_history=True,
    attach_files=True,
    embed_links=True,
)


def ticket_overwrites(
    everyone: discord.Role,
    author: discord.Member,
    board_roles: Iterable[discord.Role],
    bot_member: discord.Member,
) -> dict[discord.Role | discord.Member, discord.PermissionOverwrite]:
    """Overwrites of a ticket channel: hidden from everyone except the author, the board
    roles and the bot. Category permissions are replaced, not merged."""
    overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
        everyone: discord.PermissionOverwrite(view_channel=False),
        author: _PARTICIPANT,
    }
    for role in board_roles:
        overwrites[role] = _PARTICIPANT
    overwrites[bot_member] = _PARTICIPANT
    return overwrites


def thread_members(
    author: discord.Member, board_roles: Iterable[discord.Role]
) -> list[discord.Member]:
    """Who is added to a private ticket thread: the author and every human board member,
    each once."""
    members: dict[int, discord.Member] = {author.id: author}
    for role in board_roles:
        for member in role.members:
            if not member.bot:
                members.setdefault(member.id, member)
    return list(members.values())


def reporter_hash(salt: str, guild_id: int, user_id: int) -> str:
    """Keyed hash of an anonymous reporter. Without the secret salt the small space of
    user IDs could be brute forced, so it is an HMAC and the salt lives in ``.env``."""
    message = f"{guild_id}:{user_id}".encode()
    return hmac.new(salt.encode(), message, hashlib.sha256).hexdigest()


# --- transcripts -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TranscriptMessage:
    created_at: datetime
    author: str
    content: str
    attachments: Sequence[str] = ()
    embeds: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class TranscriptHeader:
    ticket_id: int
    category: TicketCategory
    author: str
    opened_at: datetime
    closed_at: datetime
    closed_by: str
    reason: str
    claimed_by: str | None = None


def person(name: str | None, user_id: int | None) -> str:
    if user_id is None:
        return "-"
    return f"{name or 'unknown user'} ({user_id})"


def _time(value: datetime, tz: tzinfo) -> str:
    return value.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z")


def _indented(text: str) -> str:
    return "\n    ".join(text.splitlines())


def format_transcript(
    header: TranscriptHeader,
    messages: Sequence[TranscriptMessage],
    tz: tzinfo,
    *,
    truncated: bool = False,
    unreadable: bool = False,
) -> str:
    """Plain text transcript, oldest message first. Secrets are redacted.
    ``unreadable`` marks a ticket whose history could not be fetched."""
    if unreadable:
        count = "could not be read"
    elif truncated:
        count = f"{len(messages)} (only the oldest shown)"
    else:
        count = str(len(messages))
    lines = [
        f"Ticket #{header.ticket_id} - {header.category.label}",
        f"Author: {header.author}",
        f"Opened: {_time(header.opened_at, tz)}",
        f"Claimed by: {header.claimed_by or '-'}",
        f"Closed: {_time(header.closed_at, tz)} by {header.closed_by}",
        f"Reason: {_indented(redact_secrets(header.reason))}",
        f"Messages: {count}",
        "-" * 60,
    ]
    for message in messages:
        text = _indented(redact_secrets(message.content)) if message.content else ""
        lines.append(f"[{_time(message.created_at, tz)}] {message.author}: {text}".rstrip())
        lines.extend(f"    [embed] {_indented(redact_secrets(e))}" for e in message.embeds)
        lines.extend(f"    [attachment] {a}" for a in message.attachments)
    return "\n".join(lines) + "\n"


def transcript_message(message: discord.Message) -> TranscriptMessage:
    embeds = []
    for embed in message.embeds:
        parts = [part for part in (embed.title, embed.description) if part]
        if parts:
            embeds.append(" - ".join(parts))
    return TranscriptMessage(
        created_at=message.created_at,
        author=person(message.author.name, message.author.id),
        content=message.content,
        attachments=[f"{a.filename} {a.url}" for a in message.attachments],
        embeds=embeds,
    )
