"""Panel routes for cases, logs, member search and statistics."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
from sqlalchemy import select

from bot.cogs.events.models import ClubEvent, EventAttendance, EventSignup, EventStatus
from bot.cogs.logging.models import LogEvent
from bot.cogs.moderation.models import ModCase
from bot.cogs.moderation.service import ModerationService
from bot.cogs.onboarding.models import OnboardingMember
from bot.cogs.panel.models import PanelAudit
from bot.cogs.panel.routes_moderation import collect_stats, find_members
from bot.core.modlog import LogChannel
from tests.cogs.test_panel import (
    ADMIN_ID,
    BOARD_ROLE,
    GUILD_ID,
    MEMBER_ID,
    MOD_ID,
    MOD_ROLE,
    SESSION_COOKIE,
    build_app,
    cookie,
    csrf_for,
    db,  # noqa: F401 - fixture
    log_in,
    make_client,
    panel_config,
    unsafe_headers,
)
from tests.cogs.test_panel import FakeBot as BaseFakeBot

BOT_ID, OWNER_ID, OTHER_MOD_ID = 9000, 1, 1004
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
LOG_CHANNEL_IDS = {
    LogChannel.MOD: 501,
    LogChannel.MESSAGE: 502,
    LogChannel.MEMBER: 503,
    LogChannel.SERVER: 504,
}


class FakeGuild:
    """A guild with a member list, roles ranked by ``top_role`` and the bot as ``me``."""

    def __init__(self) -> None:
        self.id = GUILD_ID
        self.name = "Club"
        self.icon = None
        self.owner_id = OWNER_ID
        self.member_count = 5
        self._members: dict[int, discord.Member] = {}
        self.me = self.add(BOT_ID, top=100, name="puszek")

    @property
    def members(self) -> list[discord.Member]:
        return list(self._members.values())

    def get_member(self, user_id: int) -> discord.Member | None:
        return self._members.get(user_id)

    def add(
        self, user_id: int, *role_ids: int, top: int = 1, name: str | None = None
    ) -> discord.Member:
        member = MagicMock(spec=discord.Member)
        member.id = user_id
        member.guild = self
        member.roles = [SimpleNamespace(id=role_id) for role_id in role_ids]
        member.top_role = top
        member.name = name or f"user{user_id}"
        member.global_name = None
        member.display_name = f"Display {member.name}"
        member.mention = f"<@{user_id}>"
        member.display_avatar.url = f"https://cdn.discordapp.com/avatars/{user_id}/a.png"
        member.__str__.return_value = member.name
        self._members[user_id] = member
        return member


class FakeChannel:
    def __init__(self, viewers: set[int], history: set[int] | None = None) -> None:
        self.viewers = viewers
        self.history = viewers if history is None else history

    def permissions_for(self, member: discord.Member) -> SimpleNamespace:
        return SimpleNamespace(
            view_channel=member.id in self.viewers,
            read_message_history=member.id in self.history,
        )


class FakeBot(BaseFakeBot):
    def __init__(self, session_factory) -> None:
        super().__init__(session_factory, panel_config())
        self.guild = FakeGuild()  # type: ignore[assignment]
        self.guild.add(ADMIN_ID, BOARD_ROLE, top=50, name="admin")
        self.guild.add(MOD_ID, MOD_ROLE, top=20, name="mod")
        self.guild.add(OTHER_MOD_ID, MOD_ROLE, top=20, name="othermod")
        self.guild.add(MEMBER_ID, top=1, name="alice")
        # Moderators see the member and message logs; only the board sees the others.
        staff = {ADMIN_ID, MOD_ID, OTHER_MOD_ID}
        self.channels: dict[LogChannel, FakeChannel] = {
            LogChannel.MESSAGE: FakeChannel(staff),
            LogChannel.MEMBER: FakeChannel(staff),
            LogChannel.SERVER: FakeChannel({ADMIN_ID}),
            LogChannel.MOD: FakeChannel({ADMIN_ID}),
        }
        self.modlog = SimpleNamespace(send=AsyncMock(), channel_for=self.channels.get)


@pytest.fixture
def bot(db) -> FakeBot:  # noqa: F811
    return FakeBot(db)


@pytest.fixture
async def client(bot):
    client = await make_client(build_app(bot))
    yield client
    await client.close()


@pytest.fixture
def moderation(bot):
    service = ModerationService(bot, clock=lambda: NOW)  # type: ignore[arg-type]
    with patch("bot.cogs.panel.routes_moderation.get_moderation", return_value=service):
        yield service


def make_case(**overrides) -> ModCase:
    values = {
        "guild_id": GUILD_ID,
        "action": "warn",
        "user_id": MEMBER_ID,
        "user_name": "alice",
        "moderator_id": MOD_ID,
        "reason": "spam",
        "created_at": NOW - timedelta(days=1),
    }
    return ModCase(**{**values, **overrides})


async def add_rows(db, *rows) -> None:  # noqa: F811
    async with db() as s, s.begin():
        s.add_all(rows)


async def get_json(client, bot, path: str, as_user: int = MOD_ID, **params):
    session = await log_in(client, bot, as_user)
    response = await client.get(path, params=params, headers=cookie(SESSION_COOKIE, session))
    return response.status, await response.json()


# Cases


async def test_cases_are_listed_newest_first_with_pages(client, bot, db) -> None:  # noqa: F811
    await add_rows(db, *(make_case(reason=f"reason {i}") for i in range(5)))
    status, body = await get_json(client, bot, "/api/cases", page="2", page_size="2")
    assert status == 200
    assert body["total"] == 5
    assert (body["page"], body["page_size"]) == (2, 2)
    assert [case["id"] for case in body["items"]] == [3, 2]
    case = body["items"][0]
    assert case["user_id"] == str(MEMBER_ID)
    assert case["moderator_id"] == str(MOD_ID)
    assert case["moderator_name"] == "Display mod"
    # SQLite drops the time zone; the API gives it back.
    assert datetime.fromisoformat(case["created_at"]) == NOW - timedelta(days=1)


async def test_case_filters(client, bot, db) -> None:  # noqa: F811
    await add_rows(
        db,
        make_case(),
        make_case(action="ban", created_at=NOW - timedelta(days=10)),
        make_case(user_id=ADMIN_ID, moderator_id=OTHER_MOD_ID),
        make_case(guild_id=GUILD_ID + 1),
    )
    session = await log_in(client, bot)

    async def ids(**params: str) -> list[int]:
        response = await client.get(
            "/api/cases", params=params, headers=cookie(SESSION_COOKIE, session)
        )
        assert response.status == 200
        return [case["id"] for case in (await response.json())["items"]]

    assert await ids() == [3, 2, 1]
    assert await ids(action="ban") == [2]
    assert await ids(user_id=str(MEMBER_ID)) == [2, 1]
    assert await ids(moderator_id=str(OTHER_MOD_ID)) == [3]
    since = (NOW - timedelta(days=5)).isoformat()
    until = (NOW - timedelta(days=5)).isoformat()
    assert await ids(since=since) == [3, 1]
    assert await ids(until=until) == [2]


@pytest.mark.parametrize(
    "params",
    [
        {"page_size": "101"},
        {"page": "0"},
        {"action": "explode"},
        {"user_id": "alice"},
        {"since": "yesterday"},
        {"since": "2026-12-10", "until": "2026-12-01"},
        {"unknown": "1"},
    ],
)
async def test_invalid_case_filters(client, bot, params) -> None:
    status, body = await get_json(client, bot, "/api/cases", **params)
    assert status == 400
    assert body["error"].startswith("Invalid value for:")
    for value in params.values():
        if value not in {"1", "0"}:
            assert value not in body["error"]


async def test_get_case(client, bot, db) -> None:  # noqa: F811
    await add_rows(db, make_case(reason="<b>spam</b>"))
    status, body = await get_json(client, bot, "/api/cases/1")
    assert status == 200
    assert body["reason"] == "<b>spam</b>"
    assert body["edited_by"] is None
    status, _ = await get_json(client, bot, "/api/cases/2")
    assert status == 404
    status, _ = await get_json(client, bot, "/api/cases/abc")
    assert status == 404


async def edit(client, bot, case_id: int, body: object, user_id: int = MOD_ID):
    session = await log_in(client, bot, user_id)
    csrf = await csrf_for(client, session)
    response = await client.patch(
        f"/api/cases/{case_id}/reason", data=json.dumps(body), headers=unsafe_headers(session, csrf)
    )
    return response.status, await response.json()


async def test_edit_reason(client, bot, db, moderation) -> None:  # noqa: F811
    await add_rows(db, make_case())
    status, body = await edit(client, bot, 1, {"reason": "  repeated spam  "})
    assert status == 200
    assert body["reason"] == "repeated spam"
    assert body["edited_by"] == str(MOD_ID)
    async with db() as s:
        case = await s.get(ModCase, 1)
        audits = await s.scalars(select(PanelAudit).where(PanelAudit.action == "case.reason"))
        audit = audits.one()
    assert case.reason == "repeated spam"
    assert audit.actor_id == MOD_ID
    assert audit.target == "case #1"
    assert json.loads(audit.before) == {"reason": "spam"}
    assert json.loads(audit.after) == {"reason": "repeated spam"}
    titles = [call.kwargs["title"] for call in bot.modlog.send.await_args_list]
    assert titles == ["Case #1 edited", "Panel change"]


async def test_edit_reason_follows_the_command_rules(client, bot, db, moderation) -> None:  # noqa: F811
    await add_rows(
        db,
        make_case(user_id=MOD_ID),  # about the editor
        make_case(user_id=ADMIN_ID),  # about someone above
        make_case(user_id=OTHER_MOD_ID),  # same rank
        make_case(action="note", reason="note"),
    )
    for case_id in (1, 2, 3):
        status, body = await edit(client, bot, case_id, {"reason": "rewritten"})
        assert status == 403, case_id
        assert body["error"].startswith(("You cannot", "Your highest role"))
    assert (await edit(client, bot, 1, {"reason": "x"}, ADMIN_ID))[0] == 200
    assert (await edit(client, bot, 4, {"reason": "   "}))[0] == 400
    assert (await edit(client, bot, 3, {"reason": "x" * 501}, ADMIN_ID))[0] == 400
    assert (await edit(client, bot, 4, {"reason": "x" * 1000}))[0] == 200
    assert (await edit(client, bot, 4, {"reason": 5}))[0] == 400
    assert (await edit(client, bot, 4, ["reason"]))[0] == 400
    assert (await edit(client, bot, 99, {"reason": "x"}))[0] == 404
    async with db() as s:
        reasons = [case.reason for case in await s.scalars(select(ModCase).order_by(ModCase.id))]
    assert reasons == ["x", "spam", "spam", "x" * 1000]


async def test_cases_of_another_server_are_hidden(client, bot, db, moderation) -> None:  # noqa: F811
    await add_rows(db, make_case(guild_id=GUILD_ID + 1, reason="elsewhere"))
    status, body = await get_json(client, bot, "/api/cases")
    assert (status, body["total"]) == (200, 0)
    assert (await get_json(client, bot, "/api/cases/1"))[0] == 404
    assert (await edit(client, bot, 1, {"reason": "x"}, ADMIN_ID))[0] == 404
    async with db() as s:
        assert (await s.scalars(select(ModCase))).one().reason == "elsewhere"


async def test_edit_reason_needs_the_moderation_module(client, bot, db) -> None:  # noqa: F811
    await add_rows(db, make_case())
    with patch("bot.cogs.panel.routes_moderation.get_moderation", return_value=None):
        status, body = await edit(client, bot, 1, {"reason": "x"})
    assert status == 503
    assert "moderation" in body["error"]


async def test_edit_reason_needs_csrf(client, bot, db, moderation) -> None:  # noqa: F811
    await add_rows(db, make_case())
    session = await log_in(client, bot)
    response = await client.patch(
        "/api/cases/1/reason", data=json.dumps({"reason": "x"}), headers=unsafe_headers(session)
    )
    assert response.status == 403


# Members


async def test_member_search(client, bot) -> None:
    status, body = await get_json(client, bot, "/api/members", query="ALI")
    assert status == 200
    assert body["members"] == [
        {
            "id": str(MEMBER_ID),
            "name": "alice",
            "display_name": "Display alice",
            "avatar": f"https://cdn.discordapp.com/avatars/{MEMBER_ID}/a.png",
        }
    ]
    status, body = await get_json(client, bot, "/api/members", query=str(ADMIN_ID))
    assert [member["id"] for member in body["members"]] == [str(ADMIN_ID)]
    assert (await get_json(client, bot, "/api/members"))[0] == 400
    assert (await get_json(client, bot, "/api/members", query="x" * 101))[0] == 400


def test_member_search_is_capped_and_puts_the_id_first() -> None:
    guild = FakeGuild()
    for user_id in range(100, 140):
        guild.add(user_id, name=f"name{user_id}")
    guild.add(12345, name="other")
    found = find_members(guild.members, "1")
    assert len(found) == 20
    assert find_members(guild.members, "12345")[0].id == 12345
    assert find_members(guild.members, "   ") == []


# Logs


def log_event(**overrides) -> LogEvent:
    values = {
        "kind": "message_delete",
        "log_channel": LogChannel.MESSAGE.value,
        "guild_id": GUILD_ID,
        "channel_id": 77,
        "subject_id": MEMBER_ID,
        "actor_id": None,
        "content": "Message deleted\nhello world",
        "created_at": NOW - timedelta(hours=1),
    }
    return LogEvent(**{**values, **overrides})


async def test_logs_show_only_channels_the_person_can_see(client, bot, db) -> None:  # noqa: F811
    await add_rows(
        db,
        log_event(),
        log_event(kind="member_join", log_channel=LogChannel.MEMBER.value),
        log_event(kind="role_create", log_channel=LogChannel.SERVER.value),
        log_event(kind="case", log_channel=LogChannel.MOD.value),
    )
    status, body = await get_json(client, bot, "/api/logs")
    assert status == 200
    assert body["channels"] == ["message_log", "member_log"]
    assert [event["kind"] for event in body["items"]] == ["member_join", "message_delete"]
    assert body["total"] == 2
    # Asking for a hidden channel gives nothing rather than an error.
    status, body = await get_json(client, bot, "/api/logs", log_channel="server_log")
    assert (status, body["items"], body["total"]) == (200, [], 0)
    status, body = await get_json(client, bot, "/api/logs", ADMIN_ID)
    assert body["total"] == 4


async def test_logs_hide_a_channel_that_is_not_configured(client, bot, db) -> None:  # noqa: F811
    await add_rows(db, log_event())
    del bot.channels[LogChannel.MESSAGE]
    status, body = await get_json(client, bot, "/api/logs", ADMIN_ID)
    assert (status, body["total"]) == (200, 0)
    assert "message_log" not in body["channels"]


async def test_log_filters(client, bot, db) -> None:  # noqa: F811
    await add_rows(
        db,
        log_event(content="Message deleted\n100% sure"),
        log_event(kind="message_edit", subject_id=ADMIN_ID, actor_id=MOD_ID, content="edit"),
        log_event(created_at=NOW - timedelta(days=3), content="old_one"),
        log_event(guild_id=GUILD_ID + 1),
    )
    session = await log_in(client, bot)

    async def ids(**params: str) -> list[int]:
        response = await client.get(
            "/api/logs", params=params, headers=cookie(SESSION_COOKIE, session)
        )
        assert response.status == 200
        return [event["id"] for event in (await response.json())["items"]]

    assert await ids() == [3, 2, 1]
    assert await ids(kind="message_edit") == [2]
    assert await ids(subject_id=str(ADMIN_ID)) == [2]
    assert await ids(actor_id=str(MOD_ID)) == [2]
    assert await ids(text="100%") == [1]
    assert await ids(text="OLD_") == [3]
    assert await ids(text="%") == [1]
    assert await ids(until=(NOW - timedelta(days=2)).isoformat()) == [3]
    assert await ids(page_size="1", page="2") == [2]


# Stats


def member_event(kind: str, created_at: datetime) -> LogEvent:
    return log_event(kind=kind, log_channel=LogChannel.MEMBER.value, created_at=created_at)


async def test_stats_count_by_type_and_week(bot, db) -> None:  # noqa: F811
    event = ClubEvent(
        guild_id=GUILD_ID,
        title="Meetup",
        description="",
        start_at=NOW - timedelta(days=2),
        end_at=NOW - timedelta(days=2, hours=-2),
        status=EventStatus.ENDED,
        channel_id=1,
        created_by=ADMIN_ID,
    )
    cancelled = ClubEvent(
        guild_id=GUILD_ID,
        title="Cancelled",
        description="",
        start_at=NOW - timedelta(days=3),
        end_at=NOW - timedelta(days=3, hours=-2),
        status=EventStatus.CANCELLED,
        channel_id=1,
        created_by=ADMIN_ID,
    )
    await add_rows(db, event, cancelled)
    await add_rows(
        db,
        make_case(created_at=NOW - timedelta(days=1)),
        make_case(created_at=NOW - timedelta(days=2)),
        make_case(action="ban", created_at=NOW - timedelta(days=9)),
        make_case(action="ban", created_at=NOW - timedelta(days=40)),  # outside the window
        make_case(guild_id=GUILD_ID + 1),
        member_event("member_join", NOW - timedelta(days=1)),
        member_event("member_join", NOW - timedelta(days=8)),
        member_event("member_leave", NOW - timedelta(days=8)),
        log_event(kind="member_join"),  # not from the member log
        OnboardingMember(guild_id=GUILD_ID, user_id=1, accepted_at=NOW - timedelta(days=15)),
        OnboardingMember(guild_id=GUILD_ID, user_id=2, accepted_at=None),
        EventSignup(event_id=event.id, user_id=1),
        EventSignup(event_id=event.id, user_id=2),
        EventSignup(event_id=cancelled.id, user_id=1),
        EventAttendance(
            event_id=event.id, user_id=1, user_name="a", checked_in_at=NOW - timedelta(days=2)
        ),
    )
    stats = await collect_stats(bot, 30, NOW)  # type: ignore[arg-type]
    assert stats.cases == {"ban": 1, "warn": 2}
    assert (stats.joins, stats.leaves, stats.rules_accepted) == (2, 1, 1)
    assert stats.events.model_dump() == {"held": 1, "cancelled": 1, "signups": 2, "check_ins": 1}
    assert len(stats.weeks) == 5
    newest, previous, older = stats.weeks[-1], stats.weeks[-2], stats.weeks[-3]
    assert newest.start == NOW - timedelta(days=7)
    assert stats.weeks[0].start == NOW - timedelta(days=30)
    assert (newest.cases, newest.joins, newest.check_ins) == ({"warn": 2}, 1, 1)
    assert (previous.cases, previous.joins, previous.leaves) == ({"ban": 1}, 1, 1)
    assert older.rules_accepted == 1


async def test_stats_hide_member_counts_without_the_member_log(client, bot, db) -> None:  # noqa: F811
    await add_rows(db, member_event("member_join", NOW - timedelta(days=1)))
    status, body = await get_json(client, bot, "/api/stats", days="7")
    assert (status, body["joins"], body["weeks"][0]["joins"]) == (200, 1, 1)
    bot.channels[LogChannel.MEMBER] = FakeChannel({ADMIN_ID})
    status, body = await get_json(client, bot, "/api/stats", days="7")
    assert status == 200
    assert (body["joins"], body["leaves"]) == (None, None)
    assert (body["weeks"][0]["joins"], body["weeks"][0]["leaves"]) == (None, None)


async def test_logs_need_the_channel_history(client, bot, db) -> None:  # noqa: F811
    await add_rows(db, log_event())
    bot.channels[LogChannel.MESSAGE] = FakeChannel({MOD_ID, ADMIN_ID}, history={ADMIN_ID})
    status, body = await get_json(client, bot, "/api/logs")
    assert (status, body["total"]) == (200, 0)
    assert "message_log" not in body["channels"]
    status, body = await get_json(client, bot, "/api/logs", ADMIN_ID)
    assert body["total"] == 1


async def test_stats_route(client, bot) -> None:
    status, body = await get_json(client, bot, "/api/stats", days="7")
    assert status == 200
    assert body["days"] == 7
    assert len(body["weeks"]) == 1
    assert body["cases"] == {}
    assert (await get_json(client, bot, "/api/stats", days="0"))[0] == 400
    assert (await get_json(client, bot, "/api/stats", days="366"))[0] == 400
