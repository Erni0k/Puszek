from __future__ import annotations

import asyncio
import itertools
import json
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import select

from bot.cogs.announcements.cog import Announcements, Draft, build_poll_view
from bot.cogs.announcements.logic import (
    announcement_mentions,
    bar,
    clean_text,
    parse_poll_custom_id,
    parse_poll_options,
    percent,
    ping_content,
    ping_role_problem,
    ping_warning,
    poll_custom_id,
    results_embed,
    tally,
    validate_poll_duration,
    validate_schedule,
    vote_change,
    winners,
)
from bot.cogs.announcements.models import Poll, PollVote, ScheduledAnnouncement
from bot.config import BotConfig
from bot.core.errors import UserFacingError
from bot.db.base import Base, create_engine, create_session_factory
from bot.utils.time import parse_duration

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
GUILD_ID = 42
CHANNEL_ID = 300
ROLE_ID = 200000000000000001
BOARD_ROLE = 600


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


def make_role(role_id: int = ROLE_ID, *, default: bool = False, mentionable: bool = True):
    role = MagicMock(spec=discord.Role)
    role.id = role_id
    role.is_default.return_value = default
    role.mentionable = mentionable
    return role


@pytest.fixture
def setup(db) -> SimpleNamespace:
    ids = itertools.count(9000)
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.owner_id = 1

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = CHANNEL_ID
    channel.guild = guild
    channel.mention = f"<#{CHANNEL_ID}>"
    channel.permissions_for.return_value = discord.Permissions.all()
    channel.send = AsyncMock(
        side_effect=lambda **kw: SimpleNamespace(id=next(ids), jump_url="https://discord.com/x")
    )
    partial = MagicMock()
    partial.edit = AsyncMock()
    channel.get_partial_message.return_value = partial

    roles = {ROLE_ID: make_role()}
    guild.get_role.side_effect = roles.get
    guild.get_channel_or_thread.side_effect = lambda cid: channel if cid == CHANNEL_ID else None
    guild.me = MagicMock(spec=discord.Member)

    clock = Clock()
    bot = SimpleNamespace(
        db=db,
        config=BotConfig.model_validate({"roles": {"board": [BOARD_ROLE]}}),
        home_guild_id=GUILD_ID,
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        modlog=SimpleNamespace(send=AsyncMock()),
        get_channel=lambda cid: channel if cid == CHANNEL_ID else None,
    )
    return SimpleNamespace(
        bot=bot,
        cog=Announcements(bot, clock),
        clock=clock,
        guild=guild,
        channel=channel,
        partial=partial,
        roles=roles,
        db=db,
    )


def admin_interaction(setup) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = 5
    member.guild = setup.guild
    member.roles = [SimpleNamespace(id=BOARD_ROLE)]
    interaction = MagicMock()
    interaction.guild = setup.guild
    interaction.user = member
    return interaction


# --- announcements: mentions -------------------------------------------------------------


def test_mentions_allow_only_the_chosen_role() -> None:
    mentions = announcement_mentions(ROLE_ID)
    assert mentions.everyone is False
    assert mentions.users is False
    assert [role.id for role in mentions.roles] == [ROLE_ID]
    assert ping_content(ROLE_ID) == f"<@&{ROLE_ID}>"


def test_no_role_means_no_mentions() -> None:
    mentions = announcement_mentions(None)
    assert mentions.everyone is False and mentions.users is False and mentions.roles is False
    assert ping_content(None) is None


def test_everyone_role_cannot_be_pinged() -> None:
    assert ping_role_problem(make_role(GUILD_ID, default=True))
    assert ping_role_problem(make_role()) is None


def test_ping_warning_for_unmentionable_role() -> None:
    assert ping_warning(make_role(mentionable=False), False)
    assert ping_warning(make_role(mentionable=False), True) is None
    assert ping_warning(make_role(), False) is None


def test_validate_schedule() -> None:
    validate_schedule(NOW + timedelta(minutes=5), NOW)
    with pytest.raises(UserFacingError, match="future"):
        validate_schedule(NOW, NOW)
    with pytest.raises(UserFacingError, match="year"):
        validate_schedule(NOW + timedelta(days=400), NOW)


async def test_post_now_pings_only_role(setup) -> None:
    draft = Draft(
        author_id=5, channel_id=CHANNEL_ID, role_id=ROLE_ID, send_at=None, title="T", content="Hi"
    )
    text = await setup.cog.confirm(admin_interaction(setup), draft)
    assert text.startswith("Posted:")
    kwargs = setup.channel.send.await_args.kwargs
    assert kwargs["content"] == f"<@&{ROLE_ID}>"
    assert kwargs["allowed_mentions"].everyone is False
    assert [r.id for r in kwargs["allowed_mentions"].roles] == [ROLE_ID]
    assert kwargs["embed"].description == "Hi"


async def test_confirm_rechecks_staff_level(setup) -> None:
    interaction = admin_interaction(setup)
    interaction.user.roles = []
    draft = Draft(author_id=5, channel_id=CHANNEL_ID, role_id=None, send_at=None, content="Hi")
    with pytest.raises(UserFacingError, match="admin"):
        await setup.cog.confirm(interaction, draft)
    setup.channel.send.assert_not_awaited()


# --- announcements: scheduling -----------------------------------------------------------


async def schedule(setup, send_at: datetime, role_id: int | None = ROLE_ID) -> str:
    draft = Draft(
        author_id=5, channel_id=CHANNEL_ID, role_id=role_id, send_at=send_at, content="Later"
    )
    return await setup.cog.confirm(admin_interaction(setup), draft)


async def scheduled_rows(db) -> list[ScheduledAnnouncement]:
    async with db() as session:
        return list(await session.scalars(select(ScheduledAnnouncement)))


async def test_scheduled_announcement_is_posted_once_when_due(setup) -> None:
    send_at = NOW + timedelta(hours=2)
    assert "Scheduled as" in await schedule(setup, send_at)
    setup.channel.send.assert_not_awaited()

    setup.clock.now = send_at - timedelta(seconds=1)
    assert await setup.cog.send_scheduled(setup.guild) == 0

    # A restarted cog picks it up from the database, even late.
    restarted = Announcements(setup.bot, Clock(send_at + timedelta(minutes=10)))
    assert await restarted.send_scheduled(setup.guild) == 1
    assert await restarted.send_scheduled(setup.guild) == 0
    setup.channel.send.assert_awaited_once()
    assert [r.id for r in setup.channel.send.await_args.kwargs["allowed_mentions"].roles] == [
        ROLE_ID
    ]
    (row,) = await scheduled_rows(setup.db)
    assert row.sent_at is not None and row.message_id is not None and not row.failed


async def test_scheduled_announcement_fails_once_when_role_deleted(setup) -> None:
    send_at = NOW + timedelta(hours=1)
    await schedule(setup, send_at)
    setup.roles.clear()
    setup.clock.now = send_at
    assert await setup.cog.send_scheduled(setup.guild) == 0
    assert await setup.cog.send_scheduled(setup.guild) == 0
    (row,) = await scheduled_rows(setup.db)
    assert row.failed and row.sent_at is None
    setup.bot.modlog.send.assert_awaited_once()
    setup.channel.send.assert_not_awaited()


async def test_scheduled_time_in_past_is_refused(setup) -> None:
    with pytest.raises(UserFacingError, match="passed"):
        await schedule(setup, NOW - timedelta(minutes=1))


async def test_cancel_scheduled(setup) -> None:
    await schedule(setup, NOW + timedelta(hours=1))
    (row,) = await scheduled_rows(setup.db)
    interaction = admin_interaction(setup)
    interaction.response.send_message = AsyncMock()
    await Announcements.cancel_scheduled.callback(setup.cog, interaction, row.id)
    assert await scheduled_rows(setup.db) == []
    with pytest.raises(UserFacingError):
        await Announcements.cancel_scheduled.callback(setup.cog, interaction, row.id)


# --- polls: pure logic -------------------------------------------------------------------


def test_parse_poll_options() -> None:
    assert parse_poll_options(" Mon | Wed ;Fri ") == ["Mon", "Wed", "Fri"]
    assert parse_poll_options("Yes||No") == ["Yes", "No"]
    with pytest.raises(UserFacingError):
        parse_poll_options("Only one")
    with pytest.raises(UserFacingError):
        parse_poll_options("|".join(str(i) for i in range(11)))
    with pytest.raises(UserFacingError, match="different"):
        parse_poll_options("Yes | yes")
    with pytest.raises(UserFacingError, match="80"):
        parse_poll_options("a" * 81 + " | b")


def test_poll_duration_limits() -> None:
    assert validate_poll_duration(parse_duration("2h")) == timedelta(hours=2)
    for text in ("30s", "31d", "nope"):
        with pytest.raises(UserFacingError):
            validate_poll_duration(parse_duration(text))


def test_vote_change() -> None:
    assert vote_change(None, 1) == 1
    assert vote_change(1, 1) is None
    assert vote_change(0, 2) == 2


def test_tally_ignores_unknown_options() -> None:
    assert tally([0, 1, 1, 2, 5, -1], 3) == [1, 2, 1]
    assert tally([], 2) == [0, 0]


def test_winners_and_percentages() -> None:
    assert winners([1, 3, 3]) == [1, 2]
    assert winners([0, 0]) == []
    assert percent(1, 3) == 33
    assert percent(0, 0) == 0
    assert bar(0, 0) == "░" * 12
    assert bar(5, 10) == "█" * 6 + "░" * 6


def test_poll_custom_ids_and_view() -> None:
    assert parse_poll_custom_id(poll_custom_id(12, 3)) == (12, 3)
    assert parse_poll_custom_id("puszek:poll:12:abc") is None
    view = build_poll_view(4, ["a", "b", "c", "d", "e", "f"])
    assert [item.item.row for item in view.children] == [0, 0, 0, 0, 0, 1]
    closed = build_poll_view(4, ["a", "b"], disabled=True)
    assert all(item.item.disabled for item in closed.children)


def test_results_embed_shows_voters_only_for_public_polls() -> None:
    public = results_embed(
        "Q?", ["A", "B"], [2, 1], anonymous=False, closed_at=NOW, voters={0: [1, 2], 1: [3]}
    )
    assert "🏆" in public.description and "67%" in public.description
    names = [field.name for field in public.fields]
    assert names == ["Total votes", "1. A", "2. B"]
    assert public.fields[1].value == "<@1>, <@2>"

    anonymous = results_embed("Q?", ["A", "B"], [2, 1], anonymous=True, closed_at=NOW)
    assert [field.name for field in anonymous.fields] == ["Total votes"]
    assert "<@" not in anonymous.description


# --- polls: database ---------------------------------------------------------------------


async def make_poll(setup, *, anonymous: bool = False, options=("A", "B", "C")) -> Poll:
    async with setup.db() as session, session.begin():
        poll = Poll(
            guild_id=GUILD_ID,
            channel_id=CHANNEL_ID,
            message_id=1234,
            created_by=5,
            question="Best day?",
            options=json.dumps(list(options)),
            anonymous=anonymous,
            ends_at=NOW + timedelta(hours=1),
        )
        session.add(poll)
    return poll


async def votes(db) -> list[tuple[int, int]]:
    async with db() as session:
        rows = await session.execute(select(PollVote.user_id, PollVote.option))
        return sorted((row.user_id, row.option) for row in rows)


async def test_voting_change_and_remove(setup) -> None:
    poll = await make_poll(setup)
    assert "A" in await setup.cog.record_vote(poll, 1, 0)
    assert "C" in await setup.cog.record_vote(poll, 1, 2)
    await setup.cog.record_vote(poll, 2, 2)
    assert await votes(setup.db) == [(1, 2), (2, 2)]
    assert "removed" in await setup.cog.record_vote(poll, 1, 2)
    assert await votes(setup.db) == [(2, 2)]


async def test_cannot_vote_after_end(setup) -> None:
    poll = await make_poll(setup)
    setup.clock.now = NOW + timedelta(hours=1)
    with pytest.raises(UserFacingError, match="closed"):
        await setup.cog.record_vote(poll, 1, 0)


async def test_vote_on_other_message_is_rejected(setup) -> None:
    poll = await make_poll(setup)
    interaction = admin_interaction(setup)
    interaction.message = SimpleNamespace(id=999)
    with pytest.raises(UserFacingError, match="no longer active"):
        await setup.cog.vote(interaction, poll.id, 0)
    interaction.message = SimpleNamespace(id=1234)
    with pytest.raises(UserFacingError, match="out of date"):
        await setup.cog.vote(interaction, poll.id, 7)


async def test_due_poll_closes_with_counts(setup) -> None:
    poll = await make_poll(setup)
    for user_id, option in [(1, 0), (2, 1), (3, 1)]:
        await setup.cog.record_vote(poll, user_id, option)
    setup.clock.now = NOW + timedelta(minutes=59)
    assert await setup.cog.close_due_polls(setup.guild) == 0

    setup.clock.now = NOW + timedelta(hours=1)
    assert await setup.cog.close_due_polls(setup.guild) == 1
    assert await setup.cog.close_due_polls(setup.guild) == 0
    async with setup.db() as session:
        stored = await session.get(Poll, poll.id)
    assert stored.closed and json.loads(stored.results) == [1, 2, 0]
    # Public poll: votes are kept and voters shown.
    assert len(await votes(setup.db)) == 3
    embed = setup.partial.edit.await_args.kwargs["embed"]
    assert "<@2>, <@3>" in [field.value for field in embed.fields]


async def test_anonymous_poll_deletes_votes_on_close(setup) -> None:
    poll = await make_poll(setup, anonymous=True)
    await setup.cog.record_vote(poll, 1, 0)
    await setup.cog.record_vote(poll, 2, 0)
    assert await setup.cog.close_poll(poll.id) == [2, 0, 0]
    assert await votes(setup.db) == []
    embed = setup.partial.edit.await_args.kwargs["embed"]
    assert all("<@" not in str(field.value) for field in embed.fields)
    assert await setup.cog.close_poll(poll.id) is None


async def test_late_refresh_does_not_replace_the_results(setup) -> None:
    poll = await make_poll(setup)
    editing, release = asyncio.Event(), asyncio.Event()
    shown = []

    async def edit(*, embed, view=None) -> None:
        editing.set()
        await release.wait()
        shown.append(embed.footer.text.startswith("Poll closed."))

    setup.partial.edit = edit
    refresh = partial(setup.cog.show_poll, poll.id)
    vote = asyncio.create_task(setup.cog.refreshes.run(poll.id, refresh))
    await editing.wait()
    assert await setup.cog.close_poll(poll.id) == [0, 0, 0]
    release.set()
    await vote
    await setup.cog.refreshes.run(poll.id, refresh)  # a vote from just before the end
    assert shown == [False, True, True]


async def test_vote_is_refused_when_the_poll_closes_after_the_click(setup) -> None:
    poll = await make_poll(setup, anonymous=True)
    await setup.cog.close_poll(poll.id)
    assert not poll.closed  # loaded before it closed
    with pytest.raises(UserFacingError, match="closed"):
        await setup.cog.record_vote(poll, 1, 0)
    assert await votes(setup.db) == []


async def test_closing_early_moves_the_end(setup) -> None:
    poll = await make_poll(setup)
    setup.clock.now = NOW + timedelta(minutes=5)
    await setup.cog.close_poll(poll.id)
    assert setup.partial.edit.await_args.kwargs["embed"].timestamp == setup.clock.now


# --- service -----------------------------------------------------------------------------


def test_clean_text_limits() -> None:
    assert clean_text("  ", " Hi ") == (None, "Hi")
    assert clean_text(" T ", "x" * 4000) == ("T", "x" * 4000)
    with pytest.raises(UserFacingError, match="empty"):
        clean_text(None, "  ")
    with pytest.raises(UserFacingError, match="4000"):
        clean_text(None, "x" * 4001)
    with pytest.raises(UserFacingError, match="256"):
        clean_text("x" * 257, "Hi")


def test_parse_send_at_uses_the_zone(setup) -> None:
    # 2026-12-07 18:00 in Warsaw is 17:00 UTC.
    assert setup.cog.service.parse_send_at("2026-12-07 18:00") == NOW + timedelta(hours=5)
    with pytest.raises(UserFacingError, match="minute"):
        setup.cog.service.parse_send_at("2026-12-07 13:00")


async def test_preview_matches_the_posted_message(setup) -> None:
    draft = Draft(
        author_id=5,
        channel_id=CHANNEL_ID,
        role_id=ROLE_ID,
        send_at=None,
        title="*T* @everyone",
        content="Hi **all**",
    )
    preview = setup.cog.service.preview(setup.guild, draft)
    await setup.cog.service.submit(setup.guild, admin_interaction(setup).user, draft)
    sent = setup.channel.send.await_args.kwargs
    assert sent["content"] == preview.content
    assert sent["embed"].to_dict() == preview.embed.to_dict()
    assert sent["allowed_mentions"].to_dict() == preview.allowed_mentions.to_dict()


async def test_service_cancel_returns_the_row(setup) -> None:
    await schedule(setup, NOW + timedelta(hours=1))
    (row,) = await scheduled_rows(setup.db)
    assert [r.id for r in await setup.cog.service.pending()] == [row.id]
    cancelled = await setup.cog.service.cancel(row.id)
    assert (cancelled.id, cancelled.content) == (row.id, "Later")
    assert await setup.cog.service.pending() == []
