from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import discord
import pytest
from sqlalchemy import select

from bot.cogs.events.cog import Events
from bot.cogs.events.logic import (
    CSV_HEADER,
    Phase,
    Reminder,
    attendance_csv,
    attendance_rows,
    check_bot_can_create_events,
    csv_safe,
    custom_id,
    due_reminder,
    event_embed,
    list_line,
    next_occurrence,
    parse_custom_id,
    parse_event_times,
    phase,
    reminder_flags,
    reminders_passed,
    validate_times,
    where_text,
)
from bot.cogs.events.models import ClubEvent, EventAttendance, EventSignup, EventStatus
from bot.cogs.events.service import NewEvent
from bot.cogs.events.views import CHECKIN, SIGNUP, EventButton, build_event_view
from bot.config import BotConfig
from bot.core.errors import MissingStaffLevelError, UserFacingError
from bot.core.permissions import StaffCheck, StaffLevel, staff_checks
from bot.db.base import Base, create_engine, create_session_factory
from bot.utils.time import format_local, parse_local_datetime

WARSAW = ZoneInfo("Europe/Warsaw")
GUILD_ID = 42
CHANNEL_ID = 300
MESSAGE_ID = 777
# 2026-12-10 18:00 in Warsaw (CET)
START = datetime(2026, 12, 10, 17, 0, tzinfo=UTC)
END = START + timedelta(hours=2)
HOUR = timedelta(hours=1)


# --- fixtures ----------------------------------------------------------------------------


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


def make_member(member_id: int, name: str = "member") -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.display_name = name
    member.send = AsyncMock()
    return member


class Setup(SimpleNamespace):
    pass


@pytest.fixture
def setup(db) -> Setup:
    ids = itertools.count(1000)
    members = {uid: make_member(uid, f"user{uid}") for uid in (1, 2, 3)}

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = CHANNEL_ID
    channel.send = AsyncMock(side_effect=lambda **kw: SimpleNamespace(id=next(ids)))
    partial = MagicMock()
    partial.edit = AsyncMock()
    channel.get_partial_message.return_value = partial

    scheduled = MagicMock()
    scheduled.status = discord.EventStatus.scheduled
    scheduled.start = AsyncMock()
    scheduled.end = AsyncMock()

    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.get_member.side_effect = members.get
    guild.get_channel.side_effect = lambda cid: channel if cid == CHANNEL_ID else None
    guild.create_scheduled_event = AsyncMock(side_effect=lambda **kw: SimpleNamespace(id=next(ids)))
    guild.get_scheduled_event.return_value = scheduled

    bot = SimpleNamespace(
        db=db,
        config=BotConfig(),
        home_guild_id=GUILD_ID,
        settings_store=SimpleNamespace(get=lambda key: None),
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        get_channel=lambda cid: channel if cid == CHANNEL_ID else None,
    )
    clock = Clock(START - timedelta(days=3))
    return Setup(
        bot=bot,
        cog=Events(bot, clock),
        clock=clock,
        guild=guild,
        channel=channel,
        scheduled=scheduled,
        members=members,
        db=db,
    )


async def add_event(db, **overrides) -> ClubEvent:
    values = {
        "guild_id": GUILD_ID,
        "title": "Workshop",
        "description": "Intro to **CTF**",
        "location": "Room 204",
        "start_at": START,
        "end_at": END,
        "channel_id": CHANNEL_ID,
        "message_id": MESSAGE_ID,
        "scheduled_event_id": 555,
        "created_by": 1,
    }
    values.update(overrides)
    async with db() as session, session.begin():
        event = ClubEvent(**values)
        session.add(event)
    return event


async def signups(db) -> list[EventSignup]:
    async with db() as session:
        return list(await session.scalars(select(EventSignup).order_by(EventSignup.user_id)))


async def events(db) -> list[ClubEvent]:
    async with db() as session:
        return list(await session.scalars(select(ClubEvent).order_by(ClubEvent.id)))


# --- times -------------------------------------------------------------------------------


def test_validate_times() -> None:
    now = START - timedelta(days=1)
    validate_times(START, END, now, weekly=True)
    with pytest.raises(UserFacingError, match="future"):
        validate_times(START, END, START + HOUR, weekly=False)
    with pytest.raises(UserFacingError, match="after the start"):
        validate_times(START, START, now, weekly=False)
    with pytest.raises(UserFacingError, match="7 days"):
        validate_times(START, START + timedelta(days=8), now, weekly=False)
    with pytest.raises(UserFacingError, match="shorter than a week"):
        validate_times(START, START + timedelta(days=7), now, weekly=True)
    with pytest.raises(UserFacingError, match="a year"):
        validate_times(START + timedelta(days=400), END + timedelta(days=400), now, weekly=False)


def test_phase() -> None:
    assert phase(START, END, START - HOUR) is Phase.UPCOMING
    assert phase(START, END, START) is Phase.RUNNING
    assert phase(START, END, END) is Phase.OVER
    # Naive datetimes from SQLite are UTC.
    assert phase(START.replace(tzinfo=None), END.replace(tzinfo=None), START) is Phase.RUNNING


def test_next_occurrence_is_a_week_later() -> None:
    start, end = next_occurrence(START, END, END, WARSAW)
    assert (start, end) == (START + timedelta(days=7), END + timedelta(days=7))


def test_next_occurrence_keeps_local_time_across_dst() -> None:
    start = parse_local_datetime("2027-03-25 18:00", WARSAW)
    end = start + 2 * HOUR
    new_start, new_end = next_occurrence(start, end, end, WARSAW)
    assert format_local(new_start, WARSAW) == "2027-04-01 18:00"
    assert format_local(new_end, WARSAW) == "2027-04-01 20:00"


def test_next_occurrence_skips_weeks_missed_offline() -> None:
    now = END + timedelta(days=15)
    start, _ = next_occurrence(START, END, now, WARSAW)
    assert start == START + timedelta(days=21)
    assert start > now


# --- reminders ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before_start", "sent_day", "sent_hour", "expected"),
    [
        (timedelta(hours=30), False, False, None),
        (timedelta(hours=24), False, False, Reminder.DAY),
        (timedelta(hours=5), False, False, Reminder.DAY),
        (timedelta(hours=5), True, False, None),
        (timedelta(minutes=60), True, False, Reminder.HOUR),
        # Offline during the 24 h reminder: only the 1 h one is sent.
        (timedelta(minutes=30), False, False, Reminder.HOUR),
        (timedelta(minutes=30), True, True, None),
        # Never after the start.
        (timedelta(0), False, False, None),
        (-HOUR, False, False, None),
    ],
)
def test_due_reminder(before_start, sent_day, sent_hour, expected) -> None:
    now = START - before_start
    assert due_reminder(START, now, sent_day=sent_day, sent_hour=sent_hour) == expected


def test_reminders_passed_for_late_signups() -> None:
    assert reminders_passed(START, START - timedelta(days=2)) == (False, False)
    assert reminders_passed(START, START - timedelta(hours=3)) == (True, False)
    assert reminders_passed(START, START - timedelta(minutes=10)) == (True, True)


def test_hour_reminder_covers_day_reminder() -> None:
    assert reminder_flags(Reminder.HOUR) == {"reminded_24h": True, "reminded_1h": True}
    assert reminder_flags(Reminder.DAY) == {"reminded_24h": True}


async def test_reminders_are_sent_once_and_survive_restart(setup) -> None:
    await add_event(setup.db)
    await setup.cog.toggle_signup((await events(setup.db))[0], 1)
    member = setup.members[1]

    setup.clock.now = START - timedelta(hours=25)
    assert await setup.cog.send_reminders(setup.guild) == 0

    setup.clock.now = START - timedelta(hours=23)
    assert await setup.cog.send_reminders(setup.guild) == 1
    assert await setup.cog.send_reminders(setup.guild) == 0
    assert member.send.await_count == 1
    assert "24 hours" in member.send.await_args.kwargs["embed"].description

    # A new cog instance (bot restart) reads the flags from the database.
    restarted = Events(setup.bot, Clock(START - timedelta(minutes=45)))
    assert await restarted.send_reminders(setup.guild) == 1
    assert await restarted.send_reminders(setup.guild) == 0
    assert member.send.await_count == 2
    assert "1 hour" in member.send.await_args.kwargs["embed"].description
    (signup,) = await signups(setup.db)
    assert signup.reminded_24h and signup.reminded_1h


async def test_reminder_missed_while_offline_sends_only_latest(setup) -> None:
    await add_event(setup.db)
    await setup.cog.toggle_signup((await events(setup.db))[0], 1)
    setup.clock.now = START - timedelta(minutes=20)
    assert await setup.cog.send_reminders(setup.guild) == 1
    assert "1 hour" in setup.members[1].send.await_args.kwargs["embed"].description
    assert await setup.cog.send_reminders(setup.guild) == 0


async def test_late_signup_skips_past_reminders(setup) -> None:
    event = await add_event(setup.db)
    setup.clock.now = START - timedelta(hours=3)
    text = await setup.cog.toggle_signup(event, 2)
    assert "1 hour before" in text
    assert await setup.cog.send_reminders(setup.guild) == 0
    setup.clock.now = START - timedelta(minutes=55)
    assert await setup.cog.send_reminders(setup.guild) == 1


async def test_failed_dm_is_not_retried(setup) -> None:
    event = await add_event(setup.db)
    await setup.cog.toggle_signup(event, 1)
    setup.members[1].send.side_effect = discord.Forbidden(MagicMock(status=403), "closed")
    setup.clock.now = START - timedelta(hours=2)
    await setup.cog.send_reminders(setup.guild)
    await setup.cog.send_reminders(setup.guild)
    assert setup.members[1].send.await_count == 1


async def test_no_reminders_for_cancelled_events_or_withdrawn_members(setup) -> None:
    cancelled = await add_event(setup.db, status=EventStatus.CANCELLED, message_id=1)
    event = await add_event(setup.db)
    await setup.cog.toggle_signup(event, 1)
    assert "no longer" in await setup.cog.toggle_signup(event, 1)
    async with setup.db() as session, session.begin():
        session.add(EventSignup(event_id=cancelled.id, user_id=2))
    setup.clock.now = START - timedelta(hours=2)
    assert await setup.cog.send_reminders(setup.guild) == 0


# --- sign-ups and attendance -------------------------------------------------------------


async def test_signup_toggles_and_closes_after_end(setup) -> None:
    event = await add_event(setup.db)
    assert "24 hours and 1 hour" in await setup.cog.toggle_signup(event, 1)
    assert [s.user_id for s in await signups(setup.db)] == [1]
    await setup.cog.toggle_signup(event, 1)
    assert await signups(setup.db) == []
    setup.clock.now = END
    with pytest.raises(UserFacingError, match="closed"):
        await setup.cog.toggle_signup(event, 1)


async def test_check_in_only_while_running(setup) -> None:
    event = await add_event(setup.db)
    member = setup.members[3]
    setup.clock.now = START - HOUR
    with pytest.raises(UserFacingError, match="while the event is running"):
        await setup.cog.check_in(event, member)
    setup.clock.now = START + HOUR
    assert "checked in" in await setup.cog.check_in(event, member)
    assert "already" in await setup.cog.check_in(event, member)
    setup.clock.now = END
    with pytest.raises(UserFacingError):
        await setup.cog.check_in(event, member)
    async with setup.db() as session:
        rows = (await session.scalars(select(EventAttendance))).all()
    assert [(r.user_id, r.user_name) for r in rows] == [(3, "user3")]


async def test_click_on_other_message_is_rejected(setup) -> None:
    event = await add_event(setup.db)
    interaction = MagicMock()
    interaction.user = setup.members[1]
    interaction.guild = setup.guild
    interaction.message = SimpleNamespace(id=MESSAGE_ID + 1)
    with pytest.raises(UserFacingError, match="no longer active"):
        await setup.cog.handle_click(interaction, SIGNUP, event.id)


def test_custom_ids_and_view() -> None:
    assert parse_custom_id(custom_id(SIGNUP, 12)) == (SIGNUP, 12)
    assert parse_custom_id(custom_id(CHECKIN, 12)) == (CHECKIN, 12)
    assert parse_custom_id("puszek:events:delete:12") is None
    assert parse_custom_id("puszek:events:signup:1234567890") is None

    event = ClubEvent(id=5, start_at=START, end_at=END, status=EventStatus.SCHEDULED)
    before = build_event_view(event, START - HOUR).children
    during = build_event_view(event, START + HOUR).children
    after = build_event_view(event, END).children
    assert [b.item.disabled for b in before] == [False, True]
    assert [b.item.disabled for b in during] == [False, False]
    assert [b.item.disabled for b in after] == [True, True]
    assert all(isinstance(item, EventButton) for item in before)


def test_event_embed_escapes_location() -> None:
    event = ClubEvent(
        id=1,
        guild_id=GUILD_ID,
        title="Talk",
        description="Hi",
        location="@everyone room",
        start_at=START,
        end_at=END,
        weekly=True,
        status=EventStatus.SCHEDULED,
        scheduled_event_id=9,
    )
    embed = event_embed(event, 3)
    values = {field.name: field.value for field in embed.fields}
    assert "@everyone" not in values["Where"]
    assert values["Signed up"] == "3"
    assert values["Repeats"] == "Every week"
    assert values["Discord event"] == f"https://discord.com/events/{GUILD_ID}/9"


# --- phases and weekly repeats -----------------------------------------------------------


async def test_phases_start_and_end_the_scheduled_event(setup) -> None:
    await add_event(setup.db)
    setup.clock.now = START + timedelta(minutes=1)
    await setup.cog.update_phases(setup.guild)
    assert (await events(setup.db))[0].status == EventStatus.ACTIVE
    setup.scheduled.start.assert_awaited_once()

    setup.scheduled.status = discord.EventStatus.active
    setup.clock.now = END
    await setup.cog.update_phases(setup.guild)
    assert (await events(setup.db))[0].status == EventStatus.ENDED
    setup.scheduled.end.assert_awaited_once()
    assert setup.channel.get_partial_message.return_value.edit.await_count == 2


async def test_weekly_event_creates_next_occurrence(setup) -> None:
    first = await add_event(setup.db, weekly=True)
    await setup.cog.toggle_signup(first, 1)
    setup.clock.now = END + timedelta(minutes=1)
    await setup.cog.run_due(setup.guild)

    old, new = await events(setup.db)
    assert old.status == EventStatus.ENDED and not old.weekly
    assert new.weekly and new.series_id == first.id
    assert new.status == EventStatus.SCHEDULED
    assert format_local(new.start_at, WARSAW) == "2026-12-17 18:00"
    assert new.scheduled_event_id is not None and new.message_id is not None
    setup.guild.create_scheduled_event.assert_awaited_once()
    # Sign-ups are per occurrence.
    assert [s.event_id for s in await signups(setup.db)] == [first.id]

    # Running again does not create another occurrence.
    await setup.cog.run_due(setup.guild)
    assert len(await events(setup.db)) == 2


async def test_publish_retry_does_not_duplicate(setup) -> None:
    event = await add_event(setup.db, scheduled_event_id=None, message_id=None)
    setup.channel.send.side_effect = discord.HTTPException(MagicMock(status=500), "down")
    with pytest.raises(discord.HTTPException):
        await setup.cog.service.publish(setup.guild, event.id)
    (stored,) = await events(setup.db)
    assert stored.scheduled_event_id is not None and stored.message_id is None

    setup.channel.send.side_effect = lambda **kw: SimpleNamespace(id=4242)
    setup.clock.now = START - HOUR
    await setup.cog.retry_publishing(setup.guild)
    (stored,) = await events(setup.db)
    assert stored.message_id == 4242
    setup.guild.create_scheduled_event.assert_awaited_once()


async def test_external_event_gets_location(setup) -> None:
    event = await add_event(setup.db, scheduled_event_id=None, message_id=None)
    await setup.cog.service.publish(setup.guild, event.id)
    kwargs = setup.guild.create_scheduled_event.await_args.kwargs
    assert kwargs["entity_type"] is discord.EntityType.external
    assert kwargs["location"] == "Room 204"
    assert kwargs["start_time"] == START
    assert kwargs["privacy_level"] is discord.PrivacyLevel.guild_only
    sent = setup.channel.send.await_args.kwargs
    assert sent["allowed_mentions"].everyone is False


# --- attendance export -------------------------------------------------------------------


def test_csv_safe() -> None:
    assert csv_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert csv_safe("+48") == "'+48"
    assert csv_safe("Ania") == "Ania"


def test_attendance_rows_and_csv() -> None:
    attendance = [
        SimpleNamespace(user_id=2, user_name="old", checked_in_at=START + HOUR),
        SimpleNamespace(user_id=3, user_name="=cmd", checked_in_at=START),
    ]
    rows = attendance_rows([1, 2], attendance, {1: "Zofia", 2: "Bartek"})
    # Attendees first, then by name.
    assert [(r.user_id, r.signed_up, r.checked_in_at is not None) for r in rows] == [
        (3, False, True),
        (2, True, True),
        (1, True, False),
    ]
    text = attendance_csv(rows, WARSAW).decode("utf-8-sig")
    lines = text.splitlines()
    assert lines[0] == ",".join(CSV_HEADER)
    assert lines[1] == "3,'=cmd,no,yes,2026-12-10 18:00"
    assert lines[2] == "2,Bartek,yes,yes,2026-12-10 19:00"
    assert lines[3] == "1,Zofia,yes,no,"


async def test_export_command_replies_ephemeral_csv(setup) -> None:
    event = await add_event(setup.db)
    await setup.cog.toggle_signup(event, 1)
    setup.clock.now = START + HOUR
    await setup.cog.check_in(event, setup.members[2])

    interaction = MagicMock()
    interaction.guild = setup.guild
    interaction.user = setup.members[1]
    interaction.response.send_message = AsyncMock()
    await Events.export.callback(setup.cog, interaction, event.id)

    kwargs = interaction.response.send_message.await_args.kwargs
    assert kwargs["ephemeral"] is True
    file = kwargs["file"]
    assert file.filename == f"attendance-{event.id}-2026-12-10.csv"
    content = file.fp.read().decode("utf-8-sig")
    assert "2,user2,no,yes" in content
    assert "1,user1,yes,no" in content


async def test_export_unknown_event(setup) -> None:
    interaction = MagicMock()
    interaction.guild = setup.guild
    interaction.user = setup.members[1]
    with pytest.raises(UserFacingError):
        await Events.export.callback(setup.cog, interaction, 999)


async def test_export_requires_admin(setup) -> None:
    moderator_role = 500
    setup.bot.config = BotConfig.model_validate({"roles": {"moderators": [moderator_role]}})
    member = MagicMock(spec=discord.Member)
    member.id = 7
    member.guild = SimpleNamespace(owner_id=1)
    member.roles = [SimpleNamespace(id=moderator_role)]
    interaction = SimpleNamespace(client=setup.bot, guild_id=GUILD_ID, user=member)
    (check,) = Events.export.checks
    with pytest.raises(MissingStaffLevelError):
        await check(interaction)
    for command in (Events.create, Events.list_, Events.cancel):
        assert staff_checks(command) == [StaffCheck(StaffLevel.MODERATOR)]
    (create_check,) = Events.create.checks
    assert await create_check(interaction)


def test_announcement_channel_needs_the_actors_permission(setup) -> None:
    actor = setup.members[1]
    allowed = {id(actor): discord.Permissions.none()}
    setup.channel.guild = setup.guild
    setup.channel.permissions_for.side_effect = lambda who: allowed.get(
        id(who), discord.Permissions.all()
    )
    with pytest.raises(UserFacingError, match="yourself"):
        setup.cog.service.announcement_channel(setup.guild, actor, setup.channel)
    allowed.clear()
    channel = setup.cog.service.announcement_channel(setup.guild, actor, setup.channel)
    assert channel is setup.channel


@pytest.mark.parametrize(
    ("typed", "found"), [("#1", [1]), ("work", [1]), ("9" * 100, []), ("\u00b2", [])]
)
async def test_event_autocomplete_accepts_any_text(setup, typed, found) -> None:
    await add_event(setup.db)
    choices = await setup.cog.event_autocomplete(MagicMock(), typed)
    assert [c.value for c in choices] == found


def test_event_text_cannot_mention() -> None:
    event = ClubEvent(id=1, title="<@&5> @everyone **x**", location="<#6> @here", start_at=START)
    for text in (list_line(event), where_text(event)):
        assert not any(raw in text for raw in ("<@", "<#", "@everyone", "@here", "**x"))


def test_create_events_permission_is_enough() -> None:
    check_bot_can_create_events(discord.Permissions(create_events=True))
    with pytest.raises(UserFacingError, match="Create Events"):
        check_bot_can_create_events(discord.Permissions(manage_events=True))


# --- service -----------------------------------------------------------------------------


def new_event(**overrides) -> NewEvent:
    values = {
        "title": "Workshop",
        "description": "Intro",
        "start_at": START,
        "end_at": END,
        "location": "Room 204",
    }
    return NewEvent(**(values | overrides))


def service_setup(setup) -> discord.Member:
    setup.channel.guild = setup.guild
    setup.channel.permissions_for.return_value = discord.Permissions.all()
    setup.guild.me.guild_permissions = discord.Permissions.all()
    setup.bot.settings_store = SimpleNamespace(
        get=lambda key: CHANNEL_ID if key == "channels.events" else None
    )
    return setup.members[1]


async def test_service_creates_and_publishes(setup) -> None:
    actor = service_setup(setup)
    event = await setup.cog.service.create(setup.guild, actor, new_event())
    assert event.message_id is not None and event.scheduled_event_id is not None
    assert [e.id for e in await setup.cog.service.upcoming()] == [event.id]


async def test_service_leaves_nothing_when_publishing_fails(setup) -> None:
    actor = service_setup(setup)
    setup.channel.send.side_effect = discord.HTTPException(MagicMock(status=403), "no")
    setup.scheduled.delete = AsyncMock()
    with pytest.raises(UserFacingError, match="could not be created"):
        await setup.cog.service.create(setup.guild, actor, new_event())
    assert await events(setup.db) == []
    setup.scheduled.delete.assert_awaited_once()


async def test_service_checks_before_storing(setup) -> None:
    actor = service_setup(setup)
    with pytest.raises(UserFacingError, match="either a location"):
        await setup.cog.service.create(setup.guild, actor, new_event(location=None))
    setup.guild.me.guild_permissions = discord.Permissions.none()
    with pytest.raises(UserFacingError, match="Create Events"):
        await setup.cog.service.create(setup.guild, actor, new_event())
    assert await events(setup.db) == []


async def test_service_cancel_notifies_and_hides_from_upcoming(setup) -> None:
    event = await add_event(setup.db, weekly=True)
    await setup.cog.toggle_signup(event, 1)
    setup.scheduled.cancel = AsyncMock()
    cancelled, notified = await setup.cog.service.cancel(setup.guild, event.id)
    assert (cancelled.status, cancelled.weekly, notified) == (EventStatus.CANCELLED, False, 1)
    setup.members[1].send.assert_awaited_once()
    assert await setup.cog.service.upcoming() == []
    with pytest.raises(UserFacingError, match="already over"):
        await setup.cog.service.cancel(setup.guild, event.id)


def test_parse_event_times_uses_the_zone() -> None:
    start, end = parse_event_times("2026-12-10T18:00", "20:00", WARSAW)
    assert (start, end) == (START, END)
    start, _ = parse_event_times("01.07.2027 18:00", "20:00", WARSAW)
    assert start == datetime(2027, 7, 1, 16, 0, tzinfo=UTC)
    with pytest.raises(UserFacingError, match="Invalid date"):
        parse_event_times("soon", "20:00", WARSAW)
