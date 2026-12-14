from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import func, select

from bot.cogs.suggestions import cog as suggestions_cog
from bot.cogs.suggestions.cog import Suggestions
from bot.cogs.suggestions.logic import (
    VOTE_TEMPLATE,
    Status,
    Tally,
    suggestion_embed,
    tally,
    thread_name,
    vote_change,
    vote_custom_id,
)
from bot.cogs.suggestions.models import Suggestion
from bot.config import BotConfig
from bot.core.errors import UserFacingError
from bot.db.base import Base, create_engine, create_session_factory

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
GUILD_ID = 42
CHANNEL_ID = 300
THREAD_ID = 301
MESSAGE_ID = 9000
AUTHOR_ID = 7


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
def setup(db) -> SimpleNamespace:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = CHANNEL_ID
    partial = MagicMock()
    partial.edit = AsyncMock()
    channel.get_partial_message.return_value = partial
    thread = MagicMock(spec=discord.Thread)
    thread.id = THREAD_ID
    thread.send = AsyncMock()
    author = MagicMock()
    author.send = AsyncMock()
    channels = {CHANNEL_ID: channel, THREAD_ID: thread}
    bot = SimpleNamespace(
        db=db,
        config=BotConfig(),
        get_cog=lambda name: None,
        home_guild_id=GUILD_ID,
        modlog=SimpleNamespace(send=AsyncMock()),
        get_channel=channels.get,
        get_user=lambda uid: author if uid == AUTHOR_ID else None,
        fetch_user=AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "unknown")),
    )
    cog = Suggestions(bot, clock=lambda: NOW)
    return SimpleNamespace(bot=bot, cog=cog, db=db, partial=partial, thread=thread, author=author)


async def add_suggestion(db, status: Status = Status.OPEN) -> Suggestion:
    async with db() as session, session.begin():
        row = Suggestion(
            guild_id=GUILD_ID,
            channel_id=CHANNEL_ID,
            message_id=MESSAGE_ID,
            thread_id=THREAD_ID,
            author_id=AUTHOR_ID,
            author_name="Ala",
            title="More CTF nights",
            details=None,
            status=status,
        )
        session.add(row)
    return row


def moderator_interaction() -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = 5
    member.display_name = "Mod"
    interaction = MagicMock()
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.user = member
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


# --- pure logic --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "clicked", "expected"),
    [
        (None, True, True),
        (None, False, False),
        (True, True, None),
        (False, False, None),
        (True, False, False),
        (False, True, True),
    ],
)
def test_vote_change(current, clicked, expected) -> None:
    assert vote_change(current, clicked) is expected


def test_tally_counts_for_and_against() -> None:
    votes = tally([True, False, True, True])
    assert votes == Tally(up=3, down=1)
    assert tally([]) == Tally()


def test_final_statuses_close_voting() -> None:
    assert Status.APPROVED.is_final and Status.REJECTED.is_final
    assert not Status.OPEN.is_final and not Status.IN_PROGRESS.is_final


def test_custom_id_matches_template() -> None:
    match = re.fullmatch(VOTE_TEMPLATE, vote_custom_id(12, False))
    assert match is not None
    assert (match["suggestion"], match["vote"]) == ("12", "down")


def test_thread_name_fits_discord_limit() -> None:
    assert thread_name(3, "x" * 200) == ("#3 " + "x" * 200)[:100]


def test_embed_escapes_user_text() -> None:
    suggestion = Suggestion(
        id=1,
        title="**bold** @everyone",
        details="<@123>",
        author_name="Ala",
        status=Status.REJECTED,
        status_comment="Not now",
    )
    embed = suggestion_embed(suggestion, Tally(2, 1))
    assert "@everyone" not in (embed.title or "")
    assert "<@123>" not in (embed.description or "")
    values = {field.name: field.value for field in embed.fields}
    assert values["For"] == "2" and values["Against"] == "1"
    assert values["Status"] == "Rejected"
    assert values["Comment from the staff"] == "Not now"


# --- votes in the database ---------------------------------------------------------------


async def test_one_vote_per_member_that_can_be_changed(setup) -> None:
    suggestion = await add_suggestion(setup.db)
    cog = setup.cog

    assert await cog.record_vote(suggestion, 1, True) == "You voted for this suggestion."
    await cog.record_vote(suggestion, 1, True)  # same button again: vote removed
    assert await cog.count_votes(suggestion.id) == Tally(0, 0)

    await cog.record_vote(suggestion, 1, True)
    await cog.record_vote(suggestion, 1, False)  # switched, still one vote
    await cog.record_vote(suggestion, 2, True)
    await cog.record_vote(suggestion, 3, True)
    assert await cog.count_votes(suggestion.id) == Tally(up=2, down=1)


async def test_votes_are_closed_after_a_final_status(setup) -> None:
    suggestion = await add_suggestion(setup.db, Status.APPROVED)
    with pytest.raises(UserFacingError):
        await setup.cog.record_vote(suggestion, 1, True)


async def test_vote_on_unknown_message_is_rejected(setup) -> None:
    suggestion = await add_suggestion(setup.db)
    interaction = moderator_interaction()
    interaction.message = SimpleNamespace(id=MESSAGE_ID + 1)
    with pytest.raises(UserFacingError):
        await setup.cog.vote(interaction, suggestion.id, True)


# --- status changes ----------------------------------------------------------------------


async def test_status_change_updates_message_thread_and_author(setup) -> None:
    suggestion = await add_suggestion(setup.db)
    await setup.cog.record_vote(suggestion, 1, True)
    interaction = moderator_interaction()
    choice = discord.app_commands.Choice(name="Rejected", value="rejected")

    await Suggestions.set_status.callback(setup.cog, interaction, suggestion.id, choice, "Later")

    async with setup.db() as session:
        stored = await session.get(Suggestion, suggestion.id)
    assert stored.status == Status.REJECTED
    assert stored.status_comment == "Later"
    assert stored.status_by == 5

    edit = setup.partial.edit.await_args.kwargs
    assert {f.name: f.value for f in edit["embed"].fields}["For"] == "1"
    assert all(item.item.disabled for item in edit["view"].children)
    setup.thread.send.assert_awaited_once()
    setup.author.send.assert_awaited_once()
    setup.bot.modlog.send.assert_awaited_once()
    assert "got a DM" in interaction.followup.send.await_args.kwargs["embed"].description


async def test_in_progress_keeps_voting_open(setup) -> None:
    suggestion = await add_suggestion(setup.db)
    interaction = moderator_interaction()
    choice = discord.app_commands.Choice(name="In progress", value="in_progress")

    await Suggestions.set_status.callback(setup.cog, interaction, suggestion.id, choice, None)

    edit = setup.partial.edit.await_args.kwargs
    assert not any(item.item.disabled for item in edit["view"].children)


async def test_status_of_unknown_suggestion(setup) -> None:
    choice = discord.app_commands.Choice(name="Approved", value="approved")
    with pytest.raises(UserFacingError):
        await Suggestions.set_status.callback(setup.cog, moderator_interaction(), 99, choice, None)


async def test_failed_dm_is_reported(setup) -> None:
    suggestion = await add_suggestion(setup.db)
    setup.author.send.side_effect = discord.Forbidden(MagicMock(status=403), "closed DMs")
    assert await setup.cog.notify_author(suggestion) is False


async def test_suggestion_text_is_checked_by_automod(setup, monkeypatch) -> None:
    automod = SimpleNamespace(ensure_postable=AsyncMock(side_effect=UserFacingError("blocked")))
    monkeypatch.setattr(suggestions_cog, "get_automod", lambda _bot: automod)
    channel = MagicMock(spec=discord.TextChannel)
    channel.permissions_for.return_value = discord.Permissions.all()
    interaction = moderator_interaction()
    interaction.user.guild.get_channel.return_value = channel
    setup.bot.settings_store = SimpleNamespace(get=lambda key: CHANNEL_ID)
    with pytest.raises(UserFacingError, match="blocked"):
        await setup.cog.post_suggestion(interaction, "Free nitro", "discord.gg/abc")
    assert "discord.gg/abc" in automod.ensure_postable.await_args.args[0]
    channel.send.assert_not_called()


async def test_failed_post_leaves_no_suggestion(setup) -> None:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = CHANNEL_ID
    channel.permissions_for.return_value = discord.Permissions.all()
    channel.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "denied"))
    interaction = moderator_interaction()
    interaction.guild.id = GUILD_ID
    interaction.user.guild = interaction.guild
    interaction.guild.get_channel.return_value = channel
    setup.bot.settings_store = SimpleNamespace(get=lambda key: CHANNEL_ID)

    with pytest.raises(discord.Forbidden):
        await setup.cog.post_suggestion(interaction, "More CTF nights", None)

    async with setup.db() as session:
        assert await session.scalar(select(func.count()).select_from(Suggestion)) == 0


async def test_simultaneous_clicks_leave_one_vote_and_no_error_report(setup) -> None:
    suggestion = await add_suggestion(setup.db)
    results = await asyncio.gather(
        *(setup.cog.record_vote(suggestion, 1, True) for _ in range(6)), return_exceptions=True
    )
    assert all(isinstance(result, str | UserFacingError) for result in results)
    assert (await setup.cog.count_votes(suggestion.id)).up <= 1
