"""Pure logic of the events module: times, reminders, recurrence, embeds and CSV."""

from __future__ import annotations

import csv
import enum
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import TYPE_CHECKING

import discord

from bot.cogs.events.models import EventStatus
from bot.core.errors import UserFacingError
from bot.utils.embeds import Colour, Trusted, escape_user_text, make_embed
from bot.utils.time import (
    DateTimeError,
    add_local_days,
    as_utc,
    discord_timestamp,
    format_local,
    parse_local_datetime,
)

if TYPE_CHECKING:
    from bot.cogs.events.models import ClubEvent, EventAttendance

MAX_DURATION = timedelta(days=7)
MAX_AHEAD = timedelta(days=365)
# Weekly occurrences skipped at most when the bot was offline for a long time.
MAX_SKIPPED_WEEKS = 520

CUSTOM_ID_TEMPLATE = r"puszek:events:(?P<action>signup|checkin):(?P<event>[0-9]{1,9})"
_CUSTOM_ID_RE = re.compile(CUSTOM_ID_TEMPLATE)


# --- times -------------------------------------------------------------------------------


def check_bot_can_create_events(permissions: discord.Permissions) -> None:
    """Create Events lets the bot create scheduled events and start, end and cancel its own."""
    if not permissions.create_events:
        raise UserFacingError("The bot needs the Create Events permission.")


def validate_times(start: datetime, end: datetime, now: datetime, *, weekly: bool) -> None:
    """Raise :class:`UserFacingError` if the event times cannot be used."""
    if start <= now:
        raise UserFacingError("The start must be in the future.")
    if end <= start:
        raise UserFacingError("The end must be after the start.")
    if end - start > MAX_DURATION:
        raise UserFacingError("An event can last at most 7 days.")
    if weekly and end - start >= timedelta(days=7):
        raise UserFacingError("A weekly event must be shorter than a week.")
    if start - now > MAX_AHEAD:
        raise UserFacingError("The start can be at most a year from now.")


def parse_event_times(start: str, end: str, tz: tzinfo) -> tuple[datetime, datetime]:
    """Start and end in ``tz`` as UTC. ``end`` may be only ``HH:MM`` on the start day."""
    try:
        start_at = parse_local_datetime(start, tz)
        return start_at, parse_local_datetime(end, tz, base=start_at)
    except DateTimeError as exc:
        raise UserFacingError(str(exc)) from None


class Phase(enum.StrEnum):
    UPCOMING = "upcoming"
    RUNNING = "running"
    OVER = "over"


def phase(start: datetime, end: datetime, now: datetime) -> Phase:
    if now < as_utc(start):
        return Phase.UPCOMING
    if now < as_utc(end):
        return Phase.RUNNING
    return Phase.OVER


def next_occurrence(
    start: datetime, end: datetime, now: datetime, tz: tzinfo
) -> tuple[datetime, datetime]:
    """The next weekly occurrence after ``start`` that has not started by ``now``.

    The local wall-clock time is kept across DST changes (18:00 stays 18:00). Weeks
    missed while the bot was offline are skipped.
    """
    weeks = 1
    while True:
        new_start = add_local_days(start, 7 * weeks, tz)
        if new_start > now or weeks >= MAX_SKIPPED_WEEKS:
            return new_start, add_local_days(end, 7 * weeks, tz)
        weeks += 1


# --- reminders ---------------------------------------------------------------------------


class Reminder(enum.StrEnum):
    DAY = "24h"
    HOUR = "1h"


REMINDER_OFFSETS = {Reminder.DAY: timedelta(hours=24), Reminder.HOUR: timedelta(hours=1)}


def due_reminder(
    start: datetime, now: datetime, *, sent_day: bool, sent_hour: bool
) -> Reminder | None:
    """The reminder to send now, or ``None``.

    Nothing is sent once the event has started. If both are due (the bot was offline
    when the 24 h reminder was due), only the 1 h reminder is sent; the caller marks
    both as sent.
    """
    start = as_utc(start)
    if now >= start:
        return None
    left = start - now
    if left <= REMINDER_OFFSETS[Reminder.HOUR]:
        return None if sent_hour else Reminder.HOUR
    if left <= REMINDER_OFFSETS[Reminder.DAY]:
        return None if sent_day else Reminder.DAY
    return None


def reminders_passed(start: datetime, signed_up_at: datetime) -> tuple[bool, bool]:
    """``(day, hour)``: reminders whose time had already come when the member signed up.

    They are stored as sent, so someone signing up 3 hours before the start gets only
    the 1 h reminder.
    """
    left = as_utc(start) - signed_up_at
    return left <= REMINDER_OFFSETS[Reminder.DAY], left <= REMINDER_OFFSETS[Reminder.HOUR]


def reminder_flags(kind: Reminder) -> dict[str, bool]:
    """Columns to set after sending ``kind``; the 1 h reminder also covers the 24 h one."""
    if kind is Reminder.HOUR:
        return {"reminded_24h": True, "reminded_1h": True}
    return {"reminded_24h": True}


# --- custom IDs --------------------------------------------------------------------------


def custom_id(action: str, event_id: int) -> str:
    return f"puszek:events:{action}:{event_id}"


def parse_custom_id(text: str) -> tuple[str, int] | None:
    match = _CUSTOM_ID_RE.fullmatch(text)
    if match is None:
        return None
    return match["action"], int(match["event"])


# --- messages ----------------------------------------------------------------------------


def where_text(event: ClubEvent) -> str:
    """Escaped location or a channel mention (bot-built)."""
    if event.voice_channel_id is not None:
        return f"<#{event.voice_channel_id}>"
    return escape_user_text(event.location or "-")


def scheduled_event_url(guild_id: int, scheduled_event_id: int | None) -> str | None:
    if scheduled_event_id is None:
        return None
    return f"https://discord.com/events/{guild_id}/{scheduled_event_id}"


_STATUS_FOOTER = {
    EventStatus.SCHEDULED: "Sign up to get a DM 24 hours and 1 hour before the start.",
    EventStatus.ACTIVE: "The event is running: press I'm here to check in.",
    EventStatus.ENDED: "This event has ended.",
    EventStatus.CANCELLED: "This event was cancelled.",
}


def event_embed(event: ClubEvent, signups: int) -> discord.Embed:
    start, end = as_utc(event.start_at), as_utc(event.end_at)
    when = f"{discord_timestamp(start, 'F')} - {discord_timestamp(end, 't')}"
    if end - start >= timedelta(days=1):
        when = f"{discord_timestamp(start, 'F')} - {discord_timestamp(end, 'F')}"
    fields: list[tuple[object, object, bool]] = [
        ("When", Trusted(f"{when}\n{discord_timestamp(start, 'R')}"), False),
        ("Where", Trusted(where_text(event)), True),
        ("Signed up", str(signups), True),
    ]
    if event.weekly:
        fields.append(("Repeats", "Every week", True))
    url = scheduled_event_url(event.guild_id, event.scheduled_event_id)
    if url and event.status in (EventStatus.SCHEDULED, EventStatus.ACTIVE):
        fields.append(("Discord event", Trusted(url), False))
    colour = {
        EventStatus.ENDED: Colour.LOG,
        EventStatus.CANCELLED: Colour.ERROR,
        EventStatus.ACTIVE: Colour.SUCCESS,
    }.get(event.status, Colour.INFO)
    title = event.title if event.status != EventStatus.CANCELLED else f"Cancelled: {event.title}"
    # The description is written by staff and keeps its markdown; embeds never ping.
    return make_embed(
        title,
        Trusted(event.description),
        colour=colour,
        fields=fields,
        footer=_STATUS_FOOTER.get(event.status),
        timestamp=False,
    )


def reminder_embed(event: ClubEvent, kind: Reminder, jump_url: str | None) -> discord.Embed:
    start = as_utc(event.start_at)
    lead = "in 24 hours" if kind is Reminder.DAY else "in 1 hour"
    fields: list[tuple[object, object, bool]] = [
        ("When", Trusted(f"{discord_timestamp(start, 'F')} ({discord_timestamp(start, 'R')})")),
        ("Where", Trusted(where_text(event))),
    ]
    if jump_url:
        fields.append(("Announcement", Trusted(jump_url)))
    return make_embed(
        f"Reminder: {event.title}",
        f"The event you signed up for starts {lead}.",
        fields=fields,
        footer="You get this because you signed up. Press Sign up again to withdraw.",
        timestamp=False,
    )


def cancelled_embed(event: ClubEvent) -> discord.Embed:
    return make_embed(
        f"Cancelled: {event.title}",
        Trusted(
            f"The event on {discord_timestamp(event.start_at, 'F')} that you signed up for "
            "was cancelled."
        ),
        colour=Colour.WARNING,
        timestamp=False,
    )


def list_line(event: ClubEvent) -> str:
    """One line of ``/event list`` (bot-built, title escaped)."""
    title = escape_user_text(event.title)
    repeat = " (weekly)" if event.weekly else ""
    return (
        f"`#{event.id}` **{title}**{repeat} - {discord_timestamp(event.start_at, 'f')}, "
        f"{len(event.signups)} signed up"
    )


def choice_name(event: ClubEvent, tz: tzinfo) -> str:
    """Autocomplete label: ``#12 Workshop (2026-12-10 18:00)``."""
    suffix = f" ({format_local(event.start_at, tz)})"
    return f"#{event.id} {event.title[: 100 - len(suffix) - 8]}{suffix}"


# --- attendance export -------------------------------------------------------------------

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

CSV_HEADER = ("user_id", "name", "signed_up", "checked_in", "checked_in_at")


def csv_safe(text: str) -> str:
    """Stop spreadsheet apps from running names like ``=HYPERLINK(...)`` as formulas."""
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


@dataclass(frozen=True, slots=True)
class AttendanceRow:
    user_id: int
    name: str
    signed_up: bool
    checked_in_at: datetime | None


def attendance_rows(
    signup_ids: Iterable[int],
    attendance: Iterable[EventAttendance],
    names: Mapping[int, str],
) -> list[AttendanceRow]:
    """Everyone who signed up or checked in; attendees first, then by name."""
    signed = set(signup_ids)
    checked = {row.user_id: row for row in attendance}
    rows = []
    for user_id in signed | set(checked):
        record = checked.get(user_id)
        name = names.get(user_id) or (record.user_name if record else None) or str(user_id)
        rows.append(
            AttendanceRow(
                user_id=user_id,
                name=name,
                signed_up=user_id in signed,
                checked_in_at=as_utc(record.checked_in_at) if record else None,
            )
        )
    rows.sort(key=lambda r: (r.checked_in_at is None, r.name.lower(), r.user_id))
    return rows


def attendance_csv(rows: Iterable[AttendanceRow], tz: tzinfo) -> bytes:
    """CSV (UTF-8 with BOM, so Excel shows Polish letters) with times in ``tz``."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for row in rows:
        writer.writerow(
            [
                str(row.user_id),
                csv_safe(row.name),
                "yes" if row.signed_up else "no",
                "yes" if row.checked_in_at else "no",
                format_local(row.checked_in_at, tz) if row.checked_in_at else "",
            ]
        )
    return buffer.getvalue().encode("utf-8-sig")


def export_filename(event: ClubEvent, tz: tzinfo) -> str:
    day = as_utc(event.start_at).astimezone(tz).strftime("%Y-%m-%d")
    return f"attendance-{event.id}-{day}.csv"
