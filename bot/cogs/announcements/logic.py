"""Pure logic of the announcements module: mentions, scheduling and poll counting."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta

import discord

from bot.core.errors import UserFacingError
from bot.utils.embeds import FIELD_VALUE_LIMIT, Colour, Trusted, escape_user_text, make_embed
from bot.utils.time import as_utc, discord_timestamp

MAX_TITLE_LENGTH = 256
MAX_CONTENT_LENGTH = 4000
MIN_SCHEDULE_AHEAD = timedelta(minutes=1)
MAX_SCHEDULE_AHEAD = timedelta(days=365)

MIN_POLL_DURATION = timedelta(minutes=1)
MAX_POLL_DURATION = timedelta(days=30)
MIN_OPTIONS = 2
MAX_OPTIONS = 10
MAX_OPTION_LENGTH = 80
BAR_WIDTH = 12

POLL_TEMPLATE = r"puszek:poll:(?P<poll>[0-9]{1,9}):(?P<option>[0-9]{1,2})"
_POLL_RE = re.compile(POLL_TEMPLATE)
_OPTION_SPLIT_RE = re.compile(r"[|;\n]")
NUMBER_EMOJI = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟")


# --- announcements -----------------------------------------------------------------------


def announcement_mentions(role_id: int | None) -> discord.AllowedMentions:
    """Only the chosen role may be pinged: no ``@everyone``, no users, no other roles."""
    if role_id is None:
        return discord.AllowedMentions.none()
    return discord.AllowedMentions(
        everyone=False, users=False, roles=[discord.Object(id=role_id)], replied_user=False
    )


def ping_role_problem(role: discord.Role) -> str | None:
    """Why ``role`` cannot be pinged by an announcement, or ``None``."""
    if role.is_default():
        return "Announcements cannot ping @everyone. Pick a role."
    return None


def ping_warning(role: discord.Role, bot_can_mention_everyone: bool) -> str | None:
    """A warning for the preview when the ping would not notify anyone."""
    if not role.mentionable and not bot_can_mention_everyone:
        return (
            "This role is not mentionable, so its members will not be notified. Turn on "
            "'Allow anyone to @mention this role' in the role settings."
        )
    return None


def clean_text(title: str | None, content: str) -> tuple[str | None, str]:
    """Stripped title (``None`` if empty) and content, within the modal's limits."""
    title = (title or "").strip() or None
    content = content.strip()
    if not content:
        raise UserFacingError("The announcement cannot be empty.")
    if title is not None and len(title) > MAX_TITLE_LENGTH:
        raise UserFacingError(f"The title can have at most {MAX_TITLE_LENGTH} characters.")
    if len(content) > MAX_CONTENT_LENGTH:
        raise UserFacingError(f"The content can have at most {MAX_CONTENT_LENGTH} characters.")
    return title, content


def validate_schedule(send_at: datetime, now: datetime) -> None:
    if send_at - now < MIN_SCHEDULE_AHEAD:
        raise UserFacingError("The time must be at least a minute in the future.")
    if send_at - now > MAX_SCHEDULE_AHEAD:
        raise UserFacingError("Announcements can be scheduled at most a year ahead.")


def announcement_embed(title: str | None, content: str) -> discord.Embed:
    # Written by staff, who use markdown on purpose; embed text never pings anyone and
    # the message content holds at most the one allowed role mention.
    return make_embed(title, Trusted(content), timestamp=False)


def ping_content(role_id: int | None) -> str | None:
    return f"<@&{role_id}>" if role_id is not None else None


# --- polls -------------------------------------------------------------------------------


def parse_poll_options(text: str) -> list[str]:
    """Options separated by ``|`` or ``;``. Raises :class:`UserFacingError`."""
    options = [part.strip() for part in _OPTION_SPLIT_RE.split(text)]
    options = [option for option in options if option]
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        raise UserFacingError(
            f"Give {MIN_OPTIONS} to {MAX_OPTIONS} options separated by |, e.g. `Yes | No`."
        )
    if any(len(option) > MAX_OPTION_LENGTH for option in options):
        raise UserFacingError(f"Each option can have at most {MAX_OPTION_LENGTH} characters.")
    if len({option.casefold() for option in options}) != len(options):
        raise UserFacingError("Each option must be different.")
    return options


def validate_poll_duration(duration: timedelta | None) -> timedelta:
    if duration is None:
        raise UserFacingError("Invalid duration. Use e.g. `30m`, `2h`, `1d` or `7d`.")
    if not MIN_POLL_DURATION <= duration <= MAX_POLL_DURATION:
        raise UserFacingError("A poll can last from 1 minute to 30 days.")
    return duration


def vote_change(current: int | None, chosen: int) -> int | None:
    """The member's vote after clicking ``chosen``: clicking the same option removes the
    vote, another option replaces it."""
    return None if current == chosen else chosen


def tally(votes: Iterable[int], option_count: int) -> list[int]:
    """Votes per option. Out-of-range values (options never offered) are ignored."""
    counts = [0] * option_count
    for option in votes:
        if 0 <= option < option_count:
            counts[option] += 1
    return counts


def winners(counts: Sequence[int]) -> list[int]:
    """Indices of the options with the most votes; empty if nobody voted."""
    best = max(counts, default=0)
    if best == 0:
        return []
    return [index for index, count in enumerate(counts) if count == best]


def percent(count: int, total: int) -> int:
    return round(100 * count / total) if total else 0


def bar(count: int, total: int, width: int = BAR_WIDTH) -> str:
    filled = round(width * count / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def poll_custom_id(poll_id: int, option: int) -> str:
    return f"puszek:poll:{poll_id}:{option}"


def parse_poll_custom_id(text: str) -> tuple[int, int] | None:
    match = _POLL_RE.fullmatch(text)
    if match is None:
        return None
    return int(match["poll"]), int(match["option"])


def dump_options(options: Sequence[str]) -> str:
    return json.dumps(list(options), ensure_ascii=False)


def load_options(stored: str) -> list[str]:
    value = json.loads(stored)
    return [str(item) for item in value] if isinstance(value, list) else []


def open_poll_embed(
    question: str, options: Sequence[str], *, anonymous: bool, ends_at: datetime, total: int
) -> discord.Embed:
    lines = [f"{NUMBER_EMOJI[i]} {escape_user_text(option)}" for i, option in enumerate(options)]
    closes_in = discord_timestamp(ends_at, "R")
    privacy = "Anonymous: nobody sees who voted." if anonymous else "Voters are shown at the end."
    return make_embed(
        question,
        Trusted("\n".join(lines)),
        fields=[
            ("Closes", Trusted(f"{discord_timestamp(ends_at, 'F')} ({closes_in})"), True),
            ("Votes", str(total), True),
        ],
        footer=f"Results are shown when the poll closes. Click again to undo your vote. {privacy}",
        timestamp=False,
    )


def _voter_list(user_ids: Sequence[int], limit: int = FIELD_VALUE_LIMIT) -> str:
    text = ""
    for index, user_id in enumerate(user_ids):
        part = f"<@{user_id}>"
        rest = len(user_ids) - index
        if len(text) + len(part) + 2 > limit - 20:
            return f"{text} and {rest} more"
        text = f"{text}, {part}" if text else part
    return text


def results_embed(
    question: str,
    options: Sequence[str],
    counts: Sequence[int],
    *,
    anonymous: bool,
    closed_at: datetime,
    voters: Mapping[int, Sequence[int]] | None = None,
) -> discord.Embed:
    """The closed poll. ``voters`` (option index -> user IDs) is shown for public polls."""
    total = sum(counts)
    top = set(winners(counts))
    lines = []
    for index, option in enumerate(options):
        mark = " 🏆" if index in top else ""
        lines.append(
            f"{NUMBER_EMOJI[index]} **{escape_user_text(option)}**{mark}\n"
            f"`{bar(counts[index], total)}` {counts[index]} ({percent(counts[index], total)}%)"
        )
    fields: list[tuple[object, object, bool]] = [("Total votes", str(total), True)]
    if not anonymous and voters:
        for index, option in enumerate(options):
            ids = voters.get(index) or []
            if ids:
                fields.append((f"{index + 1}. {option}", Trusted(_voter_list(ids)), False))
    footer = "Poll closed."
    if anonymous:
        footer += " Anonymous: individual votes were deleted."
    embed = make_embed(
        question,
        Trusted("\n".join(lines)),
        colour=Colour.SUCCESS,
        fields=fields,
        footer=footer,
        timestamp=False,
    )
    embed.timestamp = as_utc(closed_at)
    return embed
