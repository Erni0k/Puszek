"""Time helpers."""

from __future__ import annotations

import re
from datetime import timedelta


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
