from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import discord
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from bot.cogs.tickets.cog import Tickets
from bot.cogs.tickets.logic import (
    TicketCategory,
    TranscriptHeader,
    TranscriptMessage,
    format_transcript,
    is_ticket_place,
    reporter_hash,
    thread_members,
    ticket_name,
    ticket_overwrites,
)
from bot.cogs.tickets.models import AnonymousReport, Ticket
from bot.config import BotConfig, Settings, TicketsConfig
from bot.core.errors import UserFacingError
from bot.db.base import Base, create_engine, create_session_factory

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
GUILD_ID = 42
BOARD_ROLE = 600
OTHER_ROLE = 601
PARENT_ID = 700
CATEGORY_ID = 701
ARCHIVE_ID = 702
REPORTS_ID = 703
THREAD_ID = 800
SALT = "s" * 32
AUTHOR_ID = 10
BOARD_ID = 20
STRANGER_ID = 30


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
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


def make_role(role_id: int, members=()) -> MagicMock:
    role = MagicMock(spec=discord.Role)
    role.id = role_id
    role.members = list(members)
    return role


def make_member(guild, member_id: int, *, roles=(), bot: bool = False) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.name = f"user{member_id}"
    member.mention = f"<@{member_id}>"
    member.guild = guild
    member.roles = [SimpleNamespace(id=r) for r in roles]
    member.bot = bot
    return member


def make_channel(cls, channel_id: int, guild) -> MagicMock:
    channel = MagicMock(spec=cls)
    channel.id = channel_id
    channel.guild = guild
    channel.mention = f"<#{channel_id}>"
    channel.permissions_for.return_value = discord.Permissions.all()
    channel.send = AsyncMock(return_value=SimpleNamespace(id=9000, jump_url="https://x"))
    return channel


def history_of(messages):
    async def history(**kwargs):
        for message in messages[: kwargs["limit"]]:
            yield message

    return history


def build_env(db, *, mode: str = "thread", salt: str | None = SALT) -> SimpleNamespace:
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.owner_id = 1
    guild.me = make_member(guild, 999, bot=True)
    guild.default_role = make_role(GUILD_ID)

    author = make_member(guild, AUTHOR_ID)
    board = make_member(guild, BOARD_ID, roles=[BOARD_ROLE])
    stranger = make_member(guild, STRANGER_ID)
    board_role = make_role(BOARD_ROLE, [board, make_member(guild, 998, bot=True)])
    guild.get_role.side_effect = {BOARD_ROLE: board_role}.get
    guild.get_member.side_effect = {m.id: m for m in (author, board, stranger)}.get

    thread = make_channel(discord.Thread, THREAD_ID, guild)
    thread.add_user = AsyncMock()
    thread.edit = AsyncMock()
    thread.history = history_of([])
    parent = make_channel(discord.TextChannel, PARENT_ID, guild)
    parent.create_thread = AsyncMock(return_value=thread)
    category = make_channel(discord.CategoryChannel, CATEGORY_ID, guild)
    ticket_channel = make_channel(discord.TextChannel, THREAD_ID, guild)
    ticket_channel.delete = AsyncMock()
    ticket_channel.history = history_of([])
    guild.create_text_channel = AsyncMock(return_value=ticket_channel)
    archive = make_channel(discord.TextChannel, ARCHIVE_ID, guild)
    reports = make_channel(discord.TextChannel, REPORTS_ID, guild)
    channels = {
        PARENT_ID: parent,
        CATEGORY_ID: category,
        ARCHIVE_ID: archive,
        REPORTS_ID: reports,
    }
    guild.get_channel.side_effect = channels.get

    config = BotConfig.model_validate(
        {
            "roles": {"board": [BOARD_ROLE]},
            "timezone": "UTC",
            "tickets": {
                "mode": mode,
                "parent_channel": PARENT_ID,
                "category": CATEGORY_ID,
                "archive_channel": ARCHIVE_ID,
                "reports_channel": REPORTS_ID,
                "anonymous_limit": 2,
                "anonymous_window_hours": 24,
                "transcript_message_limit": 10,
            },
        }
    )
    bot = SimpleNamespace(
        db=db,
        config=config,
        settings=SimpleNamespace(ticket_hash_salt=SecretStr(salt) if salt else None),
        home_guild_id=GUILD_ID,
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
    )
    clock = Clock()
    cog = Tickets(bot, clock)
    return SimpleNamespace(
        bot=bot,
        cog=cog,
        service=cog.service,
        clock=clock,
        guild=guild,
        author=author,
        board=board,
        board_role=board_role,
        stranger=stranger,
        parent=parent,
        thread=thread,
        ticket_channel=ticket_channel,
        archive=archive,
        reports=reports,
        db=db,
    )


@pytest.fixture
def env(db) -> SimpleNamespace:
    return build_env(db)


def interaction(env, user, channel=None) -> MagicMock:
    inter = MagicMock()
    inter.guild = env.guild
    inter.guild_id = GUILD_ID
    inter.user = user
    inter.channel = channel
    inter.channel_id = channel.id if channel is not None else None
    inter.response.send_modal = AsyncMock()
    inter.response.defer = AsyncMock()
    inter.response.send_message = AsyncMock()
    inter.followup.send = AsyncMock()
    return inter


async def open_ticket(env, category=TicketCategory.QUESTION, user=None) -> Ticket:
    ticket, _ = await env.service.open(env.guild, user or env.author, category)
    return ticket


async def close(env, member, reason: str = "Done", place=None):
    return await env.service.close(env.guild, member, place or env.thread, reason)


async def tickets(db) -> list[Ticket]:
    async with db() as session:
        return list(await session.scalars(select(Ticket).order_by(Ticket.id)))


# --- logic -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("channel", "expected"),
    [
        ({"type": discord.ChannelType.private_thread, "parent_id": PARENT_ID}, True),
        ({"type": discord.ChannelType.private_thread, "parent_id": 5}, False),
        ({"type": discord.ChannelType.public_thread, "parent_id": PARENT_ID}, False),
        ({"type": discord.ChannelType.text, "category_id": CATEGORY_ID}, True),
        ({"type": discord.ChannelType.text, "category_id": None}, False),
        ({}, False),
    ],
)
def test_is_ticket_place(channel, expected) -> None:
    cfg = TicketsConfig(parent_channel=PARENT_ID, category=CATEGORY_ID)
    assert is_ticket_place(SimpleNamespace(**channel), cfg) is expected
    assert not is_ticket_place(SimpleNamespace(type=discord.ChannelType.text), TicketsConfig())


def test_ticket_name_has_no_user_name() -> None:
    assert ticket_name(7, TicketCategory.APPEAL) == "appeal-0007"


def test_overwrites_hide_ticket_from_everyone_but_author_board_and_bot(env) -> None:
    overwrites = ticket_overwrites(
        env.guild.default_role, env.author, [env.board_role], env.guild.me
    )
    assert overwrites[env.guild.default_role].view_channel is False
    for target in (env.author, env.board_role, env.guild.me):
        allow, deny = overwrites[target].pair()
        assert allow.view_channel and allow.send_messages and allow.read_message_history
        assert not deny.value
    assert set(overwrites) == {env.guild.default_role, env.author, env.board_role, env.guild.me}


def test_overwrites_grant_no_moderation_permissions(env) -> None:
    overwrites = ticket_overwrites(
        env.guild.default_role, env.author, [env.board_role], env.guild.me
    )
    allow, _ = overwrites[env.author].pair()
    assert not allow.manage_messages and not allow.manage_channels
    assert not allow.mention_everyone and not allow.manage_threads


def test_thread_members_are_author_and_human_board_members_once(env) -> None:
    second_role = make_role(OTHER_ROLE, [env.board, env.author])
    members = thread_members(env.author, [env.board_role, second_role])
    assert [m.id for m in members] == [AUTHOR_ID, BOARD_ID]


def test_reporter_hash_is_keyed_and_stable() -> None:
    digest = reporter_hash(SALT, GUILD_ID, AUTHOR_ID)
    assert digest == reporter_hash(SALT, GUILD_ID, AUTHOR_ID)
    assert len(digest) == 64
    assert str(AUTHOR_ID) not in digest
    assert digest != reporter_hash("t" * 32, GUILD_ID, AUTHOR_ID)
    assert digest != reporter_hash(SALT, GUILD_ID, AUTHOR_ID + 1)


def header(**overrides) -> TranscriptHeader:
    values = {
        "ticket_id": 3,
        "category": TicketCategory.VIOLATION,
        "author": "alice (10)",
        "opened_at": NOW,
        "closed_at": NOW + timedelta(hours=1),
        "closed_by": "bob (20)",
        "reason": "Solved",
        "claimed_by": "bob (20)",
    }
    values.update(overrides)
    return TranscriptHeader(**values)


def test_transcript_format() -> None:
    messages = [
        TranscriptMessage(NOW, "alice (10)", "Hello\nsecond line"),
        TranscriptMessage(
            NOW + timedelta(minutes=5),
            "bob (20)",
            "",
            attachments=["log.txt https://cdn/log.txt"],
            embeds=["Ticket #3 - Help me"],
        ),
    ]
    text = format_transcript(header(), messages, ZoneInfo("Europe/Warsaw"))
    assert text == (
        "Ticket #3 - Report a violation\n"
        "Author: alice (10)\n"
        "Opened: 2026-12-09 13:00:00 CET\n"
        "Claimed by: bob (20)\n"
        "Closed: 2026-12-09 14:00:00 CET by bob (20)\n"
        "Reason: Solved\n"
        "Messages: 2\n" + "-" * 60 + "\n"
        "[2026-12-09 13:00:00 CET] alice (10): Hello\n"
        "    second line\n"
        "[2026-12-09 13:05:00 CET] bob (20):\n"
        "    [embed] Ticket #3 - Help me\n"
        "    [attachment] log.txt https://cdn/log.txt\n"
    )


def test_transcript_marks_truncation_and_missing_claim() -> None:
    text = format_transcript(
        header(claimed_by=None), [TranscriptMessage(NOW, "a (1)", "x")], UTC, truncated=True
    )
    assert "Claimed by: -\n" in text
    assert "Messages: 1 (only the oldest shown)\n" in text


def test_transcript_redacts_secrets() -> None:
    token = "ghp_" + "a1B2c3D4e5" * 4
    text = format_transcript(
        header(reason=f"leaked {token}"), [TranscriptMessage(NOW, "a (1)", token)], UTC
    )
    assert token not in text


def test_salt_must_be_long_enough(monkeypatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "x")
    monkeypatch.setenv("GUILD_ID", "1")
    monkeypatch.setenv("TICKET_HASH_SALT", "short")
    with pytest.raises(ValidationError):
        Settings()
    monkeypatch.setenv("TICKET_HASH_SALT", "")
    assert Settings().ticket_hash_salt is None
    monkeypatch.setenv("TICKET_HASH_SALT", SALT)
    assert Settings().ticket_hash_salt.get_secret_value() == SALT


# --- opening and limits ------------------------------------------------------------------


async def test_thread_ticket_is_private_and_has_author_and_board(env) -> None:
    ticket = await env.cog.open_ticket(
        interaction(env, env.author), TicketCategory.QUESTION, "Help me"
    )
    kwargs = env.parent.create_thread.await_args.kwargs
    assert kwargs["type"] is discord.ChannelType.private_thread
    assert kwargs["invitable"] is False
    assert kwargs["name"] == f"question-{ticket.id:04d}"
    added = [call.args[0].id for call in env.thread.add_user.await_args_list]
    assert added == [AUTHOR_ID, BOARD_ID]
    assert ticket.channel_id == THREAD_ID
    sent = env.thread.send.await_args.kwargs
    assert sent["allowed_mentions"].roles is False
    assert sent["allowed_mentions"].everyone is False


async def test_channel_ticket_gets_private_overwrites(db) -> None:
    env = build_env(db, mode="channel")
    await open_ticket(env)
    kwargs = env.guild.create_text_channel.await_args.kwargs
    overwrites = kwargs["overwrites"]
    assert overwrites[env.guild.default_role].view_channel is False
    assert overwrites[env.author].view_channel is True
    assert overwrites[env.board_role].view_channel is True
    assert kwargs["category"].id == CATEGORY_ID


async def test_one_open_ticket_per_category(env) -> None:
    await open_ticket(env)
    with pytest.raises(UserFacingError, match="already have an open ticket"):
        await open_ticket(env)
    with pytest.raises(UserFacingError, match="already have an open ticket"):
        await env.service.ensure_can_open(env.guild, AUTHOR_ID, TicketCategory.QUESTION)
    await open_ticket(env, TicketCategory.PROPOSAL)
    await open_ticket(env, user=env.stranger)
    assert len(await tickets(env.db)) == 3


async def test_database_allows_only_one_open_ticket(env) -> None:
    async with env.db() as session, session.begin():
        session.add(Ticket(guild_id=GUILD_ID, category="question", author_id=1, opened_at=NOW))
    with pytest.raises(IntegrityError):
        async with env.db() as session, session.begin():
            session.add(Ticket(guild_id=GUILD_ID, category="question", author_id=1, opened_at=NOW))
    async with env.db() as session, session.begin():
        session.add(
            Ticket(
                guild_id=GUILD_ID, category="question", author_id=1, opened_at=NOW, closed_at=NOW
            )
        )


async def test_new_ticket_allowed_after_closing(env) -> None:
    await open_ticket(env)
    await close(env, env.author)
    await open_ticket(env)
    assert [t.closed_at is None for t in await tickets(env.db)] == [False, True]


async def test_opening_is_limited_per_person(env) -> None:
    for _ in range(env.service.cfg.open_limit):
        await open_ticket(env)
        await close(env, env.author)
    with pytest.raises(UserFacingError, match="at most 5 tickets"):
        await env.service.ensure_can_open(env.guild, AUTHOR_ID, TicketCategory.APPEAL)
    with pytest.raises(UserFacingError, match="at most 5 tickets"):
        await open_ticket(env)
    await open_ticket(env, user=env.stranger)
    env.clock.now += timedelta(hours=25)
    await open_ticket(env)


async def test_failed_creation_frees_the_slot(env) -> None:
    env.parent.create_thread.side_effect = discord.HTTPException(
        SimpleNamespace(status=403, reason="Forbidden"), "no"
    )
    with pytest.raises(UserFacingError, match="could not be created"):
        await open_ticket(env)
    assert await tickets(env.db) == []


async def test_unconfigured_tickets_are_refused(env) -> None:
    env.guild.get_channel.side_effect = {}.get
    with pytest.raises(UserFacingError, match="not set up"):
        await env.service.ensure_can_open(env.guild, AUTHOR_ID, TicketCategory.QUESTION)


# --- abandoned tickets -------------------------------------------------------------------


def place_lookup(env, *, cached: bool = False, fetch=None) -> None:
    """Make the first ticket's place uncached; ``fetch`` is what Discord answers."""
    env.guild.get_channel_or_thread.return_value = env.thread if cached else None
    env.guild.fetch_channel = AsyncMock(side_effect=fetch)


async def test_ticket_with_deleted_place_is_closed_when_reopening(env) -> None:
    first = await open_ticket(env)
    place_lookup(env, fetch=discord.NotFound(MagicMock(status=404), "Unknown Channel"))
    second = await open_ticket(env)

    old, new = await tickets(env.db)
    assert (old.id, new.id) == (first.id, second.id)
    assert old.closed_at is not None and old.closed_by is None
    assert old.close_reason == "Ticket place missing"
    assert "Messages: could not be read" in old.transcript
    assert new.closed_at is None
    fields = env.archive.send.await_args.kwargs["embed"].fields
    assert any(f.name == "Closed by" and f.value == "automatically" for f in fields)


@pytest.mark.parametrize(
    "fetch",
    [None, discord.HTTPException(MagicMock(status=500), "error")],
    ids=["archived thread", "discord error"],
)
async def test_uncached_place_is_not_abandoned_unless_discord_says_so(env, fetch) -> None:
    await open_ticket(env)
    place_lookup(env, fetch=fetch)
    with pytest.raises(UserFacingError, match="already have an open ticket"):
        await env.service.ensure_can_open(env.guild, AUTHOR_ID, TicketCategory.QUESTION)
    assert (await tickets(env.db))[0].closed_at is None


async def test_ticket_without_place_is_abandoned_after_grace_period(env) -> None:
    async with env.db() as session, session.begin():
        session.add(
            Ticket(guild_id=GUILD_ID, category="question", author_id=AUTHOR_ID, opened_at=NOW)
        )
    env.clock.now = NOW + timedelta(minutes=4)
    with pytest.raises(UserFacingError, match="already have an open ticket"):
        await open_ticket(env)
    env.clock.now = NOW + timedelta(minutes=6)
    await open_ticket(env)
    assert [t.close_reason for t in await tickets(env.db)] == ["Ticket place missing", None]


# --- claim and close ---------------------------------------------------------------------


async def test_only_board_can_claim_and_only_once(env) -> None:
    await open_ticket(env)
    with pytest.raises(UserFacingError, match="Only the board"):
        await env.service.claim(env.author, THREAD_ID)
    await env.service.claim(env.board, THREAD_ID)
    other = make_member(env.guild, 21, roles=[BOARD_ROLE])
    with pytest.raises(UserFacingError, match="already claimed"):
        await env.service.claim(other, THREAD_ID)
    assert (await tickets(env.db))[0].claimed_by == BOARD_ID


async def test_claim_race_names_the_actual_claimer(env) -> None:
    await open_ticket(env)
    stale = (await tickets(env.db))[0]
    await env.service.claim(env.board, THREAD_ID)
    env.service.ticket_in = AsyncMock(return_value=stale)
    other = make_member(env.guild, 21, roles=[BOARD_ROLE])
    with pytest.raises(UserFacingError, match=f"already claimed by <@{BOARD_ID}>"):
        await env.service.claim(other, THREAD_ID)


async def test_stranger_cannot_close(env) -> None:
    await open_ticket(env)
    with pytest.raises(UserFacingError, match="author and the board"):
        await env.service.check_close(env.stranger, THREAD_ID)
    with pytest.raises(UserFacingError, match="author and the board"):
        await close(env, env.stranger)


async def test_close_saves_transcript_and_archives(env) -> None:
    ticket = await open_ticket(env)
    env.thread.history = history_of(
        [
            SimpleNamespace(
                created_at=NOW,
                author=SimpleNamespace(name="user10", id=AUTHOR_ID),
                content="My question",
                attachments=[],
                embeds=[],
            )
        ]
    )
    closed = await close(env, env.board, "Answered")
    assert closed.archived is True

    stored = (await tickets(env.db))[0]
    assert stored.closed_by == BOARD_ID
    assert stored.close_reason == "Answered"
    assert "[2026-12-09 12:00:00 UTC] user10 (10): My question" in stored.transcript
    assert "Reason: Answered" in stored.transcript
    assert "Opened: 2026-12-09 12:00:00 UTC" in stored.transcript

    sent = env.archive.send.await_args.kwargs
    assert sent["file"].filename == f"ticket-{ticket.id}.txt"
    assert sent["file"].fp.getvalue().decode() == stored.transcript

    with pytest.raises(UserFacingError, match="already closed"):
        await close(env, env.board, "Again")


async def test_old_transcripts_are_deleted_but_tickets_stay(env) -> None:
    def ticket(closed_at: datetime | None, transcript: str | None) -> Ticket:
        return Ticket(
            guild_id=GUILD_ID,
            category="question",
            author_id=AUTHOR_ID,
            opened_at=NOW - timedelta(days=500),
            closed_at=closed_at,
            transcript=transcript,
        )

    async with env.bot.db() as session, session.begin():
        session.add_all(
            [
                ticket(NOW - timedelta(days=366), "old"),
                ticket(NOW - timedelta(days=364), "recent"),
                ticket(None, None),
            ]
        )
    assert await env.cog.service.purge_transcripts() == 1
    assert [t.transcript for t in await tickets(env.bot.db)] == [None, "recent", None]
    assert await env.cog.service.purge_transcripts() == 0


async def test_purge_task_reports_errors_and_keeps_running(env, monkeypatch) -> None:
    report = AsyncMock()
    monkeypatch.setattr("bot.cogs.tickets.cog.report_error", report)
    env.cog.service.purge_transcripts = AsyncMock(side_effect=RuntimeError)
    await env.cog.purge_task()
    report.assert_awaited_once()


async def test_retire_locks_and_archives_a_thread(env) -> None:
    await env.service.retire(env.thread, env.board, "Done")
    env.thread.edit.assert_awaited_once()
    assert env.thread.edit.await_args.kwargs["archived"] is True
    assert env.thread.edit.await_args.kwargs["locked"] is True


def chat(count: int) -> list[SimpleNamespace]:
    author = SimpleNamespace(name="user10", id=AUTHOR_ID)
    return [
        SimpleNamespace(created_at=NOW, author=author, content=f"m{i}", attachments=[], embeds=[])
        for i in range(count)
    ]


@pytest.mark.parametrize(("count", "expected"), [(10, "Messages: 10\n"), (11, "only the oldest")])
async def test_transcript_truncation_is_exact(env, count, expected) -> None:
    await open_ticket(env)
    env.thread.history = history_of(chat(count))
    await close(env, env.board)
    transcript = (await tickets(env.db))[0].transcript
    assert expected in transcript
    assert "m9" in transcript and "m10" not in transcript


async def test_close_works_when_history_cannot_be_read(env) -> None:
    await open_ticket(env)

    def failing_history(**kwargs):
        raise discord.Forbidden(MagicMock(status=403), "Missing Access")

    env.thread.history = failing_history
    await close(env, env.board)
    assert "Messages: could not be read" in (await tickets(env.db))[0].transcript


async def test_cog_close_replies_before_deleting_the_channel(db) -> None:
    env = build_env(db, mode="channel")
    env.guild.get_channel.side_effect = {CATEGORY_ID: env.guild.get_channel(CATEGORY_ID)}.get
    await open_ticket(env)
    inter = interaction(env, env.author, env.ticket_channel)
    order = []
    inter.followup.send.side_effect = lambda *args, **kwargs: order.append("reply")
    env.ticket_channel.delete.side_effect = lambda **kwargs: order.append("delete")
    await env.cog.close(inter, "Done")
    inter.response.defer.assert_awaited_once()
    assert (await tickets(env.db))[0].transcript
    assert "database only" in inter.followup.send.await_args.kwargs["embed"].description
    assert order == ["reply", "delete"]


async def test_retire_reports_failure(env) -> None:
    env.thread.send.side_effect = discord.HTTPException(MagicMock(status=403), "no")
    assert await env.service.retire(env.thread, env.board, "Done") is True
    env.thread.edit.side_effect = discord.HTTPException(MagicMock(status=403), "no")
    assert await env.service.retire(env.thread, env.board, "Done") is False


async def test_cog_close_warns_when_the_thread_stays_open(env) -> None:
    await open_ticket(env)
    env.thread.edit.side_effect = discord.HTTPException(MagicMock(status=403), "no")
    inter = interaction(env, env.board, env.thread)
    await env.cog.close(inter, "Done")
    replies = [call.kwargs["embed"] for call in inter.followup.send.await_args_list]
    assert replies[0].title == "Ticket closed"
    assert replies[1].title == "Ticket thread left open"
    assert "lock it by hand" in replies[1].description


async def test_cog_claim_announces_the_claimer(env) -> None:
    await open_ticket(env)
    inter = interaction(env, env.board, env.thread)
    await env.cog.claim(inter)
    embed = inter.response.send_message.await_args.kwargs["embed"]
    assert f"<@{BOARD_ID}>" in embed.description


# --- anonymous reports -------------------------------------------------------------------


async def test_anonymous_report_hides_author_and_stores_hash(env) -> None:
    inter = interaction(env, env.author)
    await env.cog.report(inter, "Someone shares exam answers")
    inter.response.defer.assert_awaited_once()
    assert inter.followup.send.await_args.kwargs["ephemeral"] is True
    embed = env.reports.send.await_args.kwargs["embed"]
    rendered = f"{embed.title} {embed.description} {embed.footer.text} {embed.fields}"
    assert str(AUTHOR_ID) not in rendered and "user10" not in rendered
    assert "Someone shares exam answers" in embed.description
    async with env.db() as session:
        row = await session.scalar(select(AnonymousReport))
    assert row.reporter_hash == reporter_hash(SALT, GUILD_ID, AUTHOR_ID)
    assert row.message_id == 9000


async def test_anonymous_reports_are_limited_per_person(env) -> None:
    for _ in range(2):
        await env.cog.report(interaction(env, env.author), "report")
    with pytest.raises(UserFacingError, match="at most 2"):
        await env.cog.report(interaction(env, env.author), "report")
    await env.cog.report(interaction(env, env.stranger), "report")
    env.clock.now += timedelta(hours=25)
    await env.cog.report(interaction(env, env.author), "report")


async def test_failed_report_does_not_count_toward_limit(env) -> None:
    env.reports.send.side_effect = discord.HTTPException(MagicMock(status=500), "error")
    with pytest.raises(UserFacingError, match="could not be sent"):
        await env.cog.report(interaction(env, env.author), "report")
    async with env.db() as session:
        assert await session.scalar(select(AnonymousReport)) is None


async def test_anonymous_reports_need_salt(db) -> None:
    env = build_env(db, salt=None)
    with pytest.raises(UserFacingError, match="not available"):
        await env.cog.start_anonymous(interaction(env, env.author))
