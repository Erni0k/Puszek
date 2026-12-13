from __future__ import annotations

import itertools
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from bot.cogs.starboard.cog import Starboard
from bot.cogs.starboard.logic import (
    Action,
    emoji_matches,
    is_skipped,
    star_count,
    starboard_action,
)
from bot.cogs.starboard.models import StarboardEntry
from bot.config import BotConfig
from bot.db.base import Base, create_engine, create_session_factory

GUILD_ID = 42
BOARD_ID = 500
CHANNEL_ID = 300
CATEGORY_ID = 310
AUTHOR_ID = 7
MESSAGE_ID = 1000


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


def make_channel(
    channel_id: int = CHANNEL_ID,
    *,
    category_id: int | None = CATEGORY_ID,
    public: bool = True,
    nsfw: bool = False,
) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.category_id = category_id
    channel.nsfw = nsfw
    channel.permissions_for.return_value = discord.Permissions(view_channel=public)
    return channel


def make_thread(parent: MagicMock, *, private: bool = False) -> MagicMock:
    thread = MagicMock(spec=discord.Thread)
    thread.id = 900
    thread.parent = parent
    thread.parent_id = parent.id
    thread.category_id = parent.category_id
    thread.type = (
        discord.ChannelType.private_thread if private else discord.ChannelType.public_thread
    )
    return thread


EVERYONE = MagicMock(spec=discord.Role)


# --- pure logic --------------------------------------------------------------------------


def test_author_star_does_not_count() -> None:
    assert star_count([1, 2, AUTHOR_ID], AUTHOR_ID) == 2
    assert star_count([AUTHOR_ID], AUTHOR_ID) == 0
    assert star_count([1, 1, 2], AUTHOR_ID) == 2


@pytest.mark.parametrize(
    ("stars", "posted", "expected"),
    [
        (2, False, Action.NONE),
        (3, False, Action.POST),
        (4, False, Action.POST),
        (3, True, Action.UPDATE),
        (5, True, Action.UPDATE),
        (2, True, Action.REMOVE),
        (0, True, Action.REMOVE),
    ],
)
def test_threshold(stars, posted, expected) -> None:
    assert starboard_action(stars, 3, posted) is expected


def test_threshold_of_one() -> None:
    assert starboard_action(1, 1, False) is Action.POST
    assert starboard_action(0, 1, False) is Action.NONE


def test_emoji_matching() -> None:
    assert emoji_matches(discord.PartialEmoji(name="⭐"), "⭐")
    assert not emoji_matches(discord.PartialEmoji(name="🌟"), "⭐")
    custom = discord.PartialEmoji(name="star", id=123)
    assert emoji_matches(custom, "<:star:123>")


def test_public_channel_is_not_skipped() -> None:
    assert not is_skipped(make_channel(), EVERYONE, BOARD_ID, [])
    assert not is_skipped(make_thread(make_channel()), EVERYONE, BOARD_ID, [])


@pytest.mark.parametrize(
    "channel",
    [
        make_channel(public=False),
        make_channel(nsfw=True),
        make_channel(BOARD_ID),
        make_thread(make_channel(), private=True),
        make_thread(make_channel(public=False)),
    ],
    ids=["private", "nsfw", "starboard", "private-thread", "thread-in-private-channel"],
)
def test_skipped_channels(channel) -> None:
    assert is_skipped(channel, EVERYONE, BOARD_ID, [])


def test_ignored_channel_category_and_parent() -> None:
    assert is_skipped(make_channel(), EVERYONE, BOARD_ID, [CHANNEL_ID])
    assert is_skipped(make_channel(), EVERYONE, BOARD_ID, [CATEGORY_ID])
    assert is_skipped(make_thread(make_channel()), EVERYONE, BOARD_ID, [CHANNEL_ID])
    assert not is_skipped(make_channel(), EVERYONE, BOARD_ID, [999])


# --- syncing with the database -----------------------------------------------------------


class Reaction:
    def __init__(self, emoji: str, user_ids: list[int]) -> None:
        self.emoji = emoji
        self.user_ids = user_ids

    async def users(self, limit=None):
        for user_id in self.user_ids:
            yield SimpleNamespace(id=user_id)


@pytest.fixture
def setup(db) -> SimpleNamespace:
    ids = itertools.count(5000)
    board = MagicMock(spec=discord.TextChannel)
    board.id = BOARD_ID
    board.guild = SimpleNamespace(id=GUILD_ID)
    board.send = AsyncMock(side_effect=lambda **kw: SimpleNamespace(id=next(ids)))
    copy = MagicMock()
    copy.edit = AsyncMock()
    copy.delete = AsyncMock()
    board.get_partial_message.return_value = copy

    overrides = {"starboard.threshold": 3, "channels.starboard": BOARD_ID}
    bot = SimpleNamespace(
        db=db,
        config=BotConfig(),
        home_guild_id=GUILD_ID,
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        settings_store=SimpleNamespace(get=overrides.get),
        get_channel=lambda cid: board if cid == BOARD_ID else None,
    )
    return SimpleNamespace(cog=Starboard(bot), board=board, copy=copy, db=db, overrides=overrides)


def make_message(reactors: list[int]) -> MagicMock:
    message = MagicMock(spec=discord.Message)
    message.id = MESSAGE_ID
    message.content = "Nice writeup @everyone"
    message.jump_url = "https://discord.com/channels/1/2/3"
    message.created_at = datetime(2026, 12, 14, tzinfo=UTC)
    message.attachments = []
    message.channel = SimpleNamespace(id=CHANNEL_ID)
    message.author = MagicMock()
    message.author.id = AUTHOR_ID
    message.author.display_name = "Ala"
    message.author.display_avatar.url = "https://cdn.discordapp.com/a.png"
    message.reactions = [Reaction("👍", [1, 2, 3, 4]), Reaction("⭐", reactors)]
    return message


async def stored_entry(db) -> StarboardEntry | None:
    async with db() as session:
        return await session.get(StarboardEntry, MESSAGE_ID)


async def sync(setup, reactors: list[int]) -> None:
    message = make_message(reactors)
    await setup.cog.sync(message, await setup.cog.count_stars(message), setup.board)


async def test_message_is_posted_once_threshold_is_reached(setup) -> None:
    await sync(setup, [1, 2, AUTHOR_ID])  # author's star ignored: 2 of 3
    setup.board.send.assert_not_awaited()

    await sync(setup, [1, 2, 3])
    setup.board.send.assert_awaited_once()
    kwargs = setup.board.send.await_args.kwargs
    assert kwargs["content"] == f"⭐ **3** <#{CHANNEL_ID}>"
    assert "@everyone" not in kwargs["embed"].description
    entry = await stored_entry(setup.db)
    assert entry is not None and entry.stars == 3 and entry.star_channel_id == BOARD_ID


async def test_counter_is_updated(setup) -> None:
    await sync(setup, [1, 2, 3])
    await sync(setup, [1, 2, 3, 4, 5])
    setup.board.send.assert_awaited_once()
    setup.copy.edit.assert_awaited_once_with(content=f"⭐ **5** <#{CHANNEL_ID}>")
    assert (await stored_entry(setup.db)).stars == 5


async def test_copy_is_removed_below_threshold(setup) -> None:
    await sync(setup, [1, 2, 3])
    await sync(setup, [1, 2])
    setup.copy.delete.assert_awaited_once()
    assert await stored_entry(setup.db) is None


async def test_threshold_comes_from_runtime_settings(setup) -> None:
    setup.overrides["starboard.threshold"] = 1
    await sync(setup, [1])
    setup.board.send.assert_awaited_once()


async def test_copy_deleted_by_hand_is_forgotten(setup) -> None:
    await sync(setup, [1, 2, 3])
    setup.copy.edit.side_effect = discord.NotFound(MagicMock(status=404), "gone")
    await sync(setup, [1, 2, 3, 4])
    assert await stored_entry(setup.db) is None


async def test_deleting_the_original_removes_the_copy(setup) -> None:
    await sync(setup, [1, 2, 3])
    payload = SimpleNamespace(guild_id=GUILD_ID, message_id=MESSAGE_ID)
    await setup.cog.on_raw_message_delete(payload)
    setup.copy.delete.assert_awaited_once()
    assert await stored_entry(setup.db) is None
