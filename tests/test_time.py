from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from bot.config import BotConfig
from bot.utils.time import (
    DateTimeError,
    add_local_days,
    as_utc,
    format_local,
    localize,
    parse_local_datetime,
)

WARSAW = ZoneInfo("Europe/Warsaw")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Winter: CET = UTC+1
        ("2026-12-10 18:00", datetime(2026, 12, 10, 17, 0, tzinfo=UTC)),
        ("2026-12-10T18:00", datetime(2026, 12, 10, 17, 0, tzinfo=UTC)),
        ("10.12.2026 18:00", datetime(2026, 12, 10, 17, 0, tzinfo=UTC)),
        (" 2026-12-10   9:05 ", datetime(2026, 12, 10, 8, 5, tzinfo=UTC)),
        # Summer: CEST = UTC+2
        ("2027-07-01 18:00", datetime(2027, 7, 1, 16, 0, tzinfo=UTC)),
    ],
)
def test_parse_local_datetime(text: str, expected: datetime) -> None:
    assert parse_local_datetime(text, WARSAW) == expected


def test_time_only_uses_local_day_of_base() -> None:
    # 23:30 UTC on 9 Dec is already 10 Dec in Warsaw.
    base = datetime(2026, 12, 9, 23, 30, tzinfo=UTC)
    assert parse_local_datetime("20:00", WARSAW, base=base) == datetime(
        2026, 12, 10, 19, 0, tzinfo=UTC
    )


@pytest.mark.parametrize(
    "text", ["", "tomorrow", "2026-13-01 10:00", "2026-02-30 10:00", "2026-12-10 25:00", "18:00"]
)
def test_parse_local_datetime_rejects(text: str) -> None:
    with pytest.raises(DateTimeError):
        parse_local_datetime(text, WARSAW)


def test_time_skipped_by_dst_is_rejected() -> None:
    # 2027-03-28 02:00 -> 03:00 in Warsaw
    with pytest.raises(DateTimeError, match="does not exist"):
        parse_local_datetime("2027-03-28 02:30", WARSAW)


def test_repeated_time_takes_first() -> None:
    # 2027-10-31 03:00 CEST -> 02:00 CET; 02:30 happens twice, the first is CEST.
    assert localize(datetime(2027, 10, 31, 2, 30), WARSAW) == datetime(
        2027, 10, 31, 0, 30, tzinfo=UTC
    )


def test_add_local_days_keeps_wall_clock_across_dst() -> None:
    before = parse_local_datetime("2027-03-25 18:00", WARSAW)  # CET
    after = add_local_days(before, 7, WARSAW)  # CEST
    assert format_local(after, WARSAW) == "2027-04-01 18:00"
    assert after - before == timedelta(days=7) - timedelta(hours=1)


def test_add_local_days_moves_skipped_time_forward() -> None:
    start = parse_local_datetime("2027-03-21 02:30", WARSAW)
    assert format_local(add_local_days(start, 7, WARSAW), WARSAW) == "2027-03-28 03:30"


def test_as_utc_marks_naive_values() -> None:
    naive = datetime(2026, 1, 1, 12, 0)
    assert as_utc(naive).tzinfo is UTC
    aware = datetime(2026, 1, 1, 12, 0, tzinfo=WARSAW)
    assert as_utc(aware) is aware


def test_config_timezone() -> None:
    assert BotConfig().tz == WARSAW
    assert BotConfig.model_validate({"timezone": "UTC"}).tz == ZoneInfo("UTC")
    with pytest.raises(ValidationError):
        BotConfig.model_validate({"timezone": "Mars/Olympus"})
