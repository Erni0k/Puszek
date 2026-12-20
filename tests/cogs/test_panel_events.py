"""Panel API for events and announcements."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import select

from bot.cogs.announcements.cog import Announcements
from bot.cogs.announcements.models import ScheduledAnnouncement
from bot.cogs.events.cog import Events
from bot.cogs.events.logic import CSV_HEADER
from bot.cogs.events.models import ClubEvent, EventAttendance, EventSignup, EventStatus
from bot.cogs.panel import routes_events
from bot.cogs.panel.models import PanelAudit
from bot.cogs.panel.server import SESSION_COOKIE, create_app
from bot.core.permissions import StaffLevel
from bot.db.base import Base, create_engine, create_session_factory
from tests.cogs.test_panel import (
    ADMIN_ID,
    GUILD_ID,
    MOD_ID,
    FakeBot,
    FakeGuild,
    cookie,
    csrf_for,
    log_in,
    make_client,
    panel_config,
    unsafe_headers,
)

# 2026-12-10 18:00 in Warsaw (CET, UTC+1)
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
START = datetime(2026, 12, 10, 17, 0, tzinfo=UTC)
TEXT_ID, VOICE_ID, ROLE_ID = 300, 301, 400


def make_role(role_id: int, name: str, position: int, *, default: bool = False) -> MagicMock:
    role = MagicMock(spec=discord.Role)
    role.id, role.name, role.position, role.mentionable = role_id, name, position, True
    role.is_default.return_value = default
    return role


class EventsGuild(FakeGuild):
    def __init__(self) -> None:
        super().__init__()
        ids = itertools.count(9000)
        self.me = MagicMock(spec=discord.Member)
        self.me.guild_permissions = discord.Permissions.all()
        text = MagicMock(spec=discord.TextChannel)
        text.id, text.name, text.guild, text.mention = TEXT_ID, "news", self, f"<#{TEXT_ID}>"
        text.permissions_for.return_value = discord.Permissions.all()
        text.send = AsyncMock(
            side_effect=lambda **kw: SimpleNamespace(
                id=(message_id := next(ids)),
                jump_url=f"https://discord.com/channels/{GUILD_ID}/{TEXT_ID}/{message_id}",
            )
        )
        text.get_partial_message.return_value.edit = AsyncMock()
        voice = MagicMock(spec=discord.VoiceChannel)
        voice.id, voice.name, voice.guild = VOICE_ID, "Lounge", self
        voice.permissions_for.return_value = discord.Permissions.all()
        self.text, self.voice = text, voice
        self.text_channels, self.voice_channels, self.stage_channels = [text], [voice], []
        self.channels = {TEXT_ID: text, VOICE_ID: voice}
        self.roles = [
            make_role(GUILD_ID, "@everyone", 0, default=True),
            make_role(ROLE_ID, "<b>Members</b>", 2),
        ]
        self.scheduled = MagicMock()
        self.scheduled.cancel = AsyncMock()
        self.create_scheduled_event = AsyncMock(
            side_effect=lambda **kw: SimpleNamespace(id=next(ids))
        )

    def get_channel(self, channel_id: int):
        return self.channels.get(channel_id)

    get_channel_or_thread = get_channel

    def get_role(self, role_id: int):
        return next((role for role in self.roles if role.id == role_id), None)

    def get_scheduled_event(self, event_id: int):
        return self.scheduled


class EventsBot(FakeBot):
    def __init__(self, db) -> None:
        super().__init__(db, panel_config())
        old = self.guild
        self.guild = EventsGuild()
        self.guild.members = old.members
        for member in self.guild.members.values():
            member.guild = self.guild
            member.send = AsyncMock()
        self.settings_store = SimpleNamespace(get=lambda key: None)
        self.clock = lambda: NOW
        self.loaded = {
            "Events": Events(self, self.clock),  # type: ignore[arg-type]
            "Announcements": Announcements(self, self.clock),  # type: ignore[arg-type]
        }

    def get_cog(self, name: str):
        return self.loaded.get(name)

    def get_channel(self, channel_id: int):
        return self.guild.get_channel(channel_id)


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
def bot(db) -> EventsBot:
    return EventsBot(db)


@pytest.fixture
async def client(bot):
    client = await make_client(create_app(bot))
    yield client
    await client.close()


class Caller:
    """A logged-in panel user."""

    def __init__(self, client, session: str, csrf: str) -> None:
        self.client, self.session, self.csrf = client, session, csrf

    async def get(self, path: str):
        return await self.client.get(path, headers=cookie(SESSION_COOKIE, self.session))

    async def send(self, method: str, path: str, body: object = None):
        return await self.client.request(
            method, path, json=body or {}, headers=unsafe_headers(self.session, self.csrf)
        )


async def caller(client, bot, user_id: int) -> Caller:
    session = await log_in(client, bot, user_id)
    return Caller(client, session, await csrf_for(client, session))


async def add_event(db, **overrides) -> ClubEvent:
    values = {
        "guild_id": GUILD_ID,
        "title": "Workshop",
        "description": "Intro",
        "location": "Room 204",
        "start_at": START,
        "end_at": START + timedelta(hours=2),
        "channel_id": TEXT_ID,
        "message_id": 777,
        "scheduled_event_id": 555,
        "created_by": 1,
    }
    async with db() as session, session.begin():
        event = ClubEvent(**(values | overrides))
        session.add(event)
    return event


async def audit_actions(db) -> list[tuple[int, str, str | None]]:
    async with db() as session:
        rows = await session.scalars(select(PanelAudit).order_by(PanelAudit.id))
        return [(row.actor_id, row.action, row.target) for row in rows if row.target]


NEW_EVENT = {
    "title": "Workshop",
    "description": "Intro to **CTF**",
    "start": "2026-12-10T18:00",
    "end": "20:00",
    "location": "Room 204",
    "channel_id": str(TEXT_ID),
}


# --- levels ------------------------------------------------------------------------------


def test_levels_come_from_the_commands() -> None:
    assert routes_events.EVENTS_LEVEL is StaffLevel.MODERATOR
    assert routes_events.CREATE_EVENT_LEVEL is StaffLevel.MODERATOR
    assert routes_events.CANCEL_EVENT_LEVEL is StaffLevel.MODERATOR
    assert routes_events.ATTENDANCE_LEVEL is StaffLevel.ADMIN
    assert routes_events.ANNOUNCEMENTS_LEVEL is StaffLevel.ADMIN
    assert routes_events.ANNOUNCE_LEVEL is StaffLevel.ADMIN
    assert routes_events.CANCEL_ANNOUNCEMENT_LEVEL is StaffLevel.ADMIN


async def test_moderators_cannot_use_announcements_or_attendance(client, bot, db) -> None:
    event = await add_event(db)
    mod = await caller(client, bot, MOD_ID)
    for response in (
        await mod.get("/api/announcements"),
        await mod.get(f"/api/events/{event.id}/attendance"),
        await mod.send("POST", "/api/announcements", {"channel_id": "1", "content": "x"}),
        await mod.send("DELETE", "/api/announcements/1"),
    ):
        assert response.status == 403
    bot.guild.text.send.assert_not_awaited()


async def test_disabled_module_answers_503(client, bot) -> None:
    mod = await caller(client, bot, MOD_ID)
    await bot.modules.set_enabled("events", False)
    response = await mod.get("/api/events")
    assert response.status == 503
    assert (await response.json())["error"] == "The events module is disabled."


# --- events ------------------------------------------------------------------------------


async def test_list_events_in_the_configured_zone(client, bot, db) -> None:
    await add_event(db)
    await add_event(db, title="Old", status=EventStatus.ENDED)
    mod = await caller(client, bot, MOD_ID)
    body = await (await mod.get("/api/events")).json()
    assert body["timezone"] == "Europe/Warsaw"
    (event,) = body["events"]
    assert event["title"] == "Workshop"
    assert event["start_at"] == "2026-12-10T17:00:00Z"
    assert event["start_local"] == "2026-12-10 18:00"
    assert event["message_url"] == f"https://discord.com/channels/{GUILD_ID}/{TEXT_ID}/777"
    assert body["channels"] == [{"id": str(TEXT_ID), "name": "news"}]
    assert body["voice_channels"] == [{"id": str(VOICE_ID), "name": "Lounge"}]


async def test_create_event_reads_local_time_and_records_the_change(client, bot, db) -> None:
    mod = await caller(client, bot, MOD_ID)
    response = await mod.send("POST", "/api/events", NEW_EVENT)
    assert response.status == 201
    body = await response.json()
    assert body["start_at"] == "2026-12-10T17:00:00Z"
    assert (body["start_local"], body["end_local"]) == ("2026-12-10 18:00", "2026-12-10 20:00")
    kwargs = bot.guild.create_scheduled_event.await_args.kwargs
    assert kwargs["start_time"] == START
    sent = bot.guild.text.send.await_args.kwargs
    assert sent["allowed_mentions"].everyone is False
    assert await audit_actions(db) == [(MOD_ID, "events.create", f"event #{body['id']}")]
    bot.modlog.send.assert_awaited_once()


async def test_create_event_in_summer_time(client, bot) -> None:
    mod = await caller(client, bot, MOD_ID)
    body = {**NEW_EVENT, "start": "2027-07-01 18:00", "end": "2027-07-01 20:00"}
    bot.clock = lambda: datetime(2027, 6, 1, tzinfo=UTC)
    bot.loaded["Events"].service.clock = bot.clock
    answer = await (await mod.send("POST", "/api/events", body)).json()
    assert answer["start_at"] == "2027-07-01T16:00:00Z"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"location": None}, "Give either a location or a voice channel."),
        ({"start": "2026-12-01 18:00", "end": "20:00"}, "The start must be in the future."),
        ({"start": "tomorrow"}, "Invalid date or time."),
        ({"title": "x" * 101}, "Invalid title"),
        ({"admin": True}, "Invalid admin"),
        ({"voice_channel_id": str(TEXT_ID), "location": None}, "Pick a voice or stage channel"),
    ],
)
async def test_create_event_refuses_bad_input(client, bot, db, change, message) -> None:
    mod = await caller(client, bot, MOD_ID)
    response = await mod.send("POST", "/api/events", {**NEW_EVENT, **change})
    assert response.status == 400
    body = await response.json()
    assert body["error"].startswith(message)
    assert body["error_id"] is None
    async with db() as session:
        assert (await session.scalars(select(ClubEvent))).all() == []
    assert await audit_actions(db) == []


async def test_voice_channels_the_moderator_cannot_see_are_hidden(client, bot, db) -> None:
    bot.guild.voice.permissions_for.return_value = discord.Permissions.none()
    mod = await caller(client, bot, MOD_ID)
    assert (await (await mod.get("/api/events")).json())["voice_channels"] == []
    body = {**NEW_EVENT, "voice_channel_id": str(VOICE_ID), "location": None}
    response = await mod.send("POST", "/api/events", body)
    assert response.status == 400
    assert (await response.json())["error"].startswith("Pick a voice or stage channel")
    bot.guild.create_scheduled_event.assert_not_awaited()


async def test_create_event_needs_the_csrf_token(client, bot) -> None:
    mod = await caller(client, bot, MOD_ID)
    mod.csrf = "wrong"
    assert (await mod.send("POST", "/api/events", NEW_EVENT)).status == 403
    bot.guild.create_scheduled_event.assert_not_awaited()


async def test_cancel_event(client, bot, db) -> None:
    event = await add_event(db)
    async with db() as session, session.begin():
        session.add(EventSignup(event_id=event.id, user_id=ADMIN_ID))
    mod = await caller(client, bot, MOD_ID)
    response = await mod.send("DELETE", f"/api/events/{event.id}")
    assert response.status == 200
    body = await response.json()
    assert body["event"]["status"] == "cancelled"
    assert body["notified"] == 1
    bot.guild.scheduled.cancel.assert_awaited_once()
    assert await audit_actions(db) == [(MOD_ID, "events.cancel", f"event #{event.id}")]
    again = await mod.send("DELETE", f"/api/events/{event.id}")
    assert (again.status, (await again.json())["error"]) == (400, "This event is already over.")


async def test_events_of_another_server_are_refused(client, bot, db) -> None:
    event = await add_event(db, guild_id=GUILD_ID + 1)
    admin = await caller(client, bot, ADMIN_ID)
    for method, path in (
        ("DELETE", f"/api/events/{event.id}"),
        ("GET", f"/api/events/{event.id}/attendance"),
    ):
        response = await admin.send(method, path) if method != "GET" else await admin.get(path)
        assert response.status == 400, path
    async with db() as session:
        assert (await session.get(ClubEvent, event.id)).status == event.status


async def add_attendance(db, event: ClubEvent) -> None:
    async with db() as session, session.begin():
        session.add(EventSignup(event_id=event.id, user_id=ADMIN_ID))
        session.add(
            EventAttendance(
                event_id=event.id, user_id=5, user_name="=HYPERLINK(1)", checked_in_at=START
            )
        )


async def test_attendance_json_has_the_csv_columns(client, bot, db) -> None:
    event = await add_event(db)
    await add_attendance(db, event)
    admin = await caller(client, bot, ADMIN_ID)
    body = await (await admin.get(f"/api/events/{event.id}/attendance")).json()
    assert body["event"]["id"] == event.id
    assert [tuple(row) for row in body["rows"]] == [CSV_HEADER, CSV_HEADER]
    assert body["rows"][0] == {
        "user_id": "5",
        "name": "=HYPERLINK(1)",
        "signed_up": False,
        "checked_in": True,
        "checked_in_at": "2026-12-10 18:00",
    }
    assert body["rows"][1]["name"] == f"user{ADMIN_ID}"


async def test_attendance_csv_is_the_command_export(client, bot, db) -> None:
    event = await add_event(db)
    await add_attendance(db, event)
    admin = await caller(client, bot, ADMIN_ID)
    response = await admin.get(f"/api/events/{event.id}/attendance?format=csv")
    assert response.status == 200
    assert response.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert response.headers["Content-Disposition"] == (
        f'attachment; filename="attendance-{event.id}-2026-12-10.csv"'
    )
    lines = (await response.read()).decode("utf-8-sig").splitlines()
    assert lines == [
        ",".join(CSV_HEADER),
        "5,'=HYPERLINK(1),no,yes,2026-12-10 18:00",
        f"{ADMIN_ID},user{ADMIN_ID},yes,no,",
    ]


async def test_unknown_event(client, bot) -> None:
    admin = await caller(client, bot, ADMIN_ID)
    response = await admin.get("/api/events/999/attendance")
    assert response.status == 400
    assert (await response.json())["error"] == "There is no event with that number."


# --- announcements -----------------------------------------------------------------------


ANNOUNCEMENT = {
    "channel_id": str(TEXT_ID),
    "role_id": str(ROLE_ID),
    "title": "Meeting *today* @everyone",
    "content": "Come to **room 204**",
}


async def test_list_announcements_offers_roles_but_not_everyone(client, bot) -> None:
    admin = await caller(client, bot, ADMIN_ID)
    body = await (await admin.get("/api/announcements")).json()
    assert body["timezone"] == "Europe/Warsaw"
    assert body["roles"] == [{"id": str(ROLE_ID), "name": "<b>Members</b>"}]
    assert body["channels"] == [{"id": str(TEXT_ID), "name": "news"}]
    assert body["scheduled"] == []


async def test_dry_run_shows_the_exact_message_and_sends_nothing(client, bot, db) -> None:
    admin = await caller(client, bot, ADMIN_ID)
    response = await admin.send("POST", "/api/announcements", {**ANNOUNCEMENT, "dry_run": True})
    assert response.status == 200
    body = await response.json()
    assert body["status"] == "preview"
    preview = body["preview"]
    assert preview["content"] == f"<@&{ROLE_ID}>"
    assert preview["allowed_mentions"] == {
        "everyone": False,
        "users": False,
        "roles": [str(ROLE_ID)],
    }
    assert preview["role_name"] == "<b>Members</b>"
    assert preview["warning"] is None
    bot.guild.text.send.assert_not_awaited()
    assert await audit_actions(db) == []

    posted = await (await admin.send("POST", "/api/announcements", ANNOUNCEMENT)).json()
    assert posted["status"] == "posted"
    sent = bot.guild.text.send.await_args.kwargs
    assert sent["content"] == preview["content"]
    assert sent["embed"].title == preview["embed_title"]
    assert sent["embed"].description == preview["embed_description"]
    # The title is escaped on Discord, so the preview shows the escaped text.
    assert preview["embed_title"] != ANNOUNCEMENT["title"]
    assert sent["allowed_mentions"].everyone is False
    assert sent["allowed_mentions"].users is False
    assert [role.id for role in sent["allowed_mentions"].roles] == [ROLE_ID]
    assert posted["message_url"].startswith(f"https://discord.com/channels/{GUILD_ID}/")
    ((actor, action, _),) = await audit_actions(db)
    assert (actor, action) == (ADMIN_ID, "announcements.post")


async def test_no_role_means_no_mentions(client, bot) -> None:
    admin = await caller(client, bot, ADMIN_ID)
    body = {**ANNOUNCEMENT, "role_id": None, "content": "<@&400> @everyone"}
    await admin.send("POST", "/api/announcements", body)
    sent = bot.guild.text.send.await_args.kwargs
    assert sent["content"] is None
    mentions = sent["allowed_mentions"]
    assert mentions.everyone is False and mentions.users is False and mentions.roles is False


async def test_preview_warns_about_a_role_nobody_hears(client, bot) -> None:
    bot.guild.roles[1].mentionable = False
    bot.guild.me.guild_permissions = discord.Permissions.none()
    admin = await caller(client, bot, ADMIN_ID)
    body = await (
        await admin.send("POST", "/api/announcements", {**ANNOUNCEMENT, "dry_run": True})
    ).json()
    assert "not mentionable" in body["preview"]["warning"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"role_id": str(GUILD_ID)}, "Announcements cannot ping @everyone."),
        ({"role_id": "12345"}, "There is no such role."),
        ({"channel_id": "12345"}, "Pick a text channel on this server."),
        ({"content": "   "}, "The announcement cannot be empty."),
        ({"content": "x" * 4001}, "Invalid content"),
        ({"title": "x" * 257}, "Invalid title"),
        ({"send_at": "2026-12-07 12:00"}, "The time must be at least a minute in the future."),
        ({"send_at": "2026-03-29 02:30"}, "That time does not exist"),
    ],
)
async def test_announcement_checks(client, bot, change, message) -> None:
    admin = await caller(client, bot, ADMIN_ID)
    response = await admin.send("POST", "/api/announcements", {**ANNOUNCEMENT, **change})
    assert response.status == 400
    assert (await response.json())["error"].startswith(message)
    bot.guild.text.send.assert_not_awaited()


async def test_member_who_cannot_post_in_the_channel_is_refused(client, bot) -> None:
    admin = await caller(client, bot, ADMIN_ID)
    actor = bot.guild.members[ADMIN_ID]
    bot.guild.text.permissions_for.side_effect = lambda who: (
        discord.Permissions.none() if who is actor else discord.Permissions.all()
    )
    response = await admin.send("POST", "/api/announcements", ANNOUNCEMENT)
    assert response.status == 400
    assert (await response.json())["error"] == f"You cannot send messages in <#{TEXT_ID}>."


async def test_schedule_list_and_cancel(client, bot, db) -> None:
    admin = await caller(client, bot, ADMIN_ID)
    body = {**ANNOUNCEMENT, "send_at": "2026-12-10 18:00"}
    response = await admin.send("POST", "/api/announcements", body)
    assert response.status == 201
    answer = await response.json()
    assert answer["status"] == "scheduled"
    scheduled = answer["scheduled"]
    assert scheduled["send_at"] == "2026-12-10T17:00:00Z"
    assert scheduled["send_at_local"] == "2026-12-10 18:00"
    assert answer["preview"]["send_at_local"] == "2026-12-10 18:00"
    bot.guild.text.send.assert_not_awaited()

    listed = await (await admin.get("/api/announcements")).json()
    assert [row["id"] for row in listed["scheduled"]] == [scheduled["id"]]

    cancelled = await admin.send("DELETE", f"/api/announcements/{scheduled['id']}")
    assert cancelled.status == 200
    async with db() as session:
        assert (await session.scalars(select(ScheduledAnnouncement))).all() == []
    assert [action for _, action, _ in await audit_actions(db)] == [
        "announcements.schedule",
        "announcements.cancel",
    ]
    again = await admin.send("DELETE", f"/api/announcements/{scheduled['id']}")
    assert again.status == 400
