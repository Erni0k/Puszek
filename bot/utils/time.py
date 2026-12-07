"""Time helpers."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, tzinfo


def format_duration(delta: timedelta) -> str:
    """Format a duration as e.g. ``2d 3h 4m 5s``."""
    total = max(int(delta.total_seconds()), 0)
    days, rest = divmod(total, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes, seconds = divmod(rest, 60)
    parts = [f"{days}d"] if days else []
    if days or hours:
        parts.append(f"{hours}h")
    if days or hours or minutes:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


_DURATION_RE = re.compile(r"(\d{1,6})\s*([smhdw])", re.IGNORECASE)
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3_600, "d": 86_400, "w": 604_800}


def parse_duration(text: str) -> timedelta | None:
    """Parse e.g. ``90s``, ``10m``, ``1h30m``, ``7d`` or ``2w``. ``None`` if invalid."""
    cleaned = text.strip().replace(" ", "").lower()
    if not cleaned or len(cleaned) > 40:
        return None
    position = 0
    total = 0
    for match in _DURATION_RE.finditer(cleaned):
        if match.start() != position:
            return None
        total += int(match.group(1)) * _UNIT_SECONDS[match.group(2).lower()]
        position = match.end()
    if position != len(cleaned) or total <= 0:
        return None
    return timedelta(seconds=total)


# --- local dates and times ---------------------------------------------------------------

_DATE_TIME_RES = (
    # 2026-12-10 18:00, 2026-12-10T18:00
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})[ T]+(?P<H>\d{1,2}):(?P<M>\d{2})"),
    # 10.12.2026 18:00
    re.compile(r"(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>\d{4})\s+(?P<H>\d{1,2}):(?P<M>\d{2})"),
)
_TIME_RE = re.compile(r"(?P<H>\d{1,2}):(?P<M>\d{2})")

DATE_TIME_HELP = "Use e.g. `2026-12-10 18:00` or `10.12.2026 18:00`."


class DateTimeError(ValueError):
    """Invalid date or time. The message is safe to show to the user."""


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; they are stored in UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def localize(naive: datetime, tz: tzinfo) -> datetime:
    """Attach ``tz`` to a wall-clock time and return it in UTC.

    Times skipped by a DST change (e.g. 02:30 on the last Sunday of March in
    Europe/Warsaw) are rejected; repeated times (the autumn change) take the first one.
    """
    aware = naive.replace(tzinfo=tz, fold=0)
    utc = aware.astimezone(UTC)
    if utc.astimezone(tz).replace(tzinfo=None) != naive:
        raise DateTimeError("That time does not exist (clocks change then).")
    return utc


def parse_local_datetime(text: str, tz: tzinfo, *, base: datetime | None = None) -> datetime:
    """Parse a date and time in ``tz`` (or only ``HH:MM`` on the local day of ``base``).

    Returns an aware UTC datetime. Raises :class:`DateTimeError` on invalid input.
    """
    cleaned = text.strip()
    parts: dict[str, int] | None = None
    if len(cleaned) <= 40:
        for pattern in _DATE_TIME_RES:
            match = pattern.fullmatch(cleaned)
            if match:
                parts = {key: int(value) for key, value in match.groupdict().items()}
                break
        if parts is None and base is not None:
            match = _TIME_RE.fullmatch(cleaned)
            if match:
                day = as_utc(base).astimezone(tz)
                parts = {"y": day.year, "m": day.month, "d": day.day}
                parts |= {key: int(value) for key, value in match.groupdict().items()}
    if parts is None:
        raise DateTimeError(f"Invalid date or time. {DATE_TIME_HELP}")
    try:
        naive = datetime(parts["y"], parts["m"], parts["d"], parts["H"], parts["M"])
    except ValueError:
        raise DateTimeError(f"Invalid date or time. {DATE_TIME_HELP}") from None
    return localize(naive, tz)


def add_local_days(value: datetime, days: int, tz: tzinfo) -> datetime:
    """Move ``value`` by whole days keeping the local wall-clock time (DST-aware).

    An event at 18:00 stays at 18:00 local time when the clocks change.
    """
    local = as_utc(value).astimezone(tz).replace(tzinfo=None) + timedelta(days=days)
    aware = local.replace(tzinfo=tz, fold=0)
    # A time skipped by DST moves forward by the gap (e.g. 02:30 becomes 03:30).
    return aware.astimezone(UTC)


def format_local(value: datetime, tz: tzinfo) -> str:
    """``2026-12-10 18:00`` in ``tz``."""
    return as_utc(value).astimezone(tz).strftime("%Y-%m-%d %H:%M")


def discord_timestamp(value: datetime, style: str = "F") -> str:
    """A ``<t:...>`` tag; Discord shows it in each reader's own time zone."""
    return f"<t:{int(as_utc(value).timestamp())}:{style}>"
