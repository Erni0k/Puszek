from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from bot.cogs.knowledge.cog import Knowledge, TagModal
from bot.cogs.knowledge.logic import (
    CONTENT_MAX,
    TagStore,
    check_content,
    find_category,
    matching_names,
    normalize_tag_name,
)
from bot.cogs.knowledge.models import Tag
from bot.config import BotConfig
from bot.core.cooldowns import Cooldowns
from bot.core.errors import UserFacingError
from bot.db.base import Base, create_engine, create_session_factory

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
GUILD_ID = 42
MOD_ROLE = 600
MOD_ID = 20
MEMBER_ID = 30


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


def build(db, resources: list | None = None) -> SimpleNamespace:
    data: dict = {"roles": {"moderators": [MOD_ROLE]}}
    if resources is not None:
        data["knowledge"] = {"resources": resources}
    bot = SimpleNamespace(
        db=db,
        config=BotConfig.model_validate(data),
        home_guild_id=GUILD_ID,
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        modlog=SimpleNamespace(send=AsyncMock()),
    )
    bot.cooldowns = Cooldowns(bot)
    cog = Knowledge(bot, clock=lambda: NOW)
    return SimpleNamespace(bot=bot, cog=cog)


def make_member(member_id: int, roles=()) -> MagicMock:
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.owner_id = 1
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.guild = guild
    member.mention = f"<@{member_id}>"
    member.roles = [SimpleNamespace(id=r) for r in roles]
    return member


def interaction(member_id: int = MOD_ID, roles=(MOD_ROLE,), client=None) -> MagicMock:
    inter = MagicMock(spec=discord.Interaction)
    inter.client = client
    inter.user = make_member(member_id, roles)
    inter.guild_id = GUILD_ID
    inter.response = MagicMock()
    inter.response.send_message = AsyncMock()
    inter.response.send_modal = AsyncMock()
    return inter


# --- names, content, autocomplete --------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"), [("Nmap", "nmap"), (" sql-injection ", "sql-injection"), ("a_1", "a_1")]
)
def test_normalize_tag_name(raw: str, expected: str) -> None:
    assert normalize_tag_name(raw) == expected


@pytest.mark.parametrize("raw", ["", "-start", "with space", "zażółć", "x" * 33, "@everyone"])
def test_normalize_tag_name_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_tag_name(raw)


def test_check_content() -> None:
    assert check_content("  hello  ") == "hello"
    with pytest.raises(ValueError):
        check_content("   ")
    with pytest.raises(ValueError):
        check_content("x" * (CONTENT_MAX + 1))


def test_matching_names_prefers_prefix() -> None:
    names = {"web", "burp", "websockets", "rev-web", "nmap"}
    assert matching_names(names, "web") == ["web", "websockets", "rev-web"]
    assert matching_names(names, "") == sorted(names)
    assert len(matching_names({f"t{i}" for i in range(40)}, "t")) == 25


# --- storage -----------------------------------------------------------------------------


async def test_tag_store_lifecycle(db) -> None:
    store = TagStore(db)
    await store.add("nmap", "Use `nmap -sV`.", author_id=MOD_ID)
    with pytest.raises(ValueError, match="already exists"):
        await store.add("nmap", "other", author_id=MOD_ID)
    assert await store.names() == {"nmap"}

    assert await store.use("nmap") == "Use `nmap -sV`."
    assert await store.use("nmap") == "Use `nmap -sV`."
    assert await store.use("missing") is None

    assert await store.edit("nmap", "New text", MOD_ID, NOW) == "Use `nmap -sV`."
    tag = await store.get("nmap")
    assert tag is not None
    assert (tag.content, tag.uses, tag.updated_by) == ("New text", 2, MOD_ID)

    assert await store.delete("nmap") == "New text"
    assert await store.names() == set()
    with pytest.raises(ValueError):
        await store.delete("nmap")
    with pytest.raises(ValueError):
        await store.edit("nmap", "x", MOD_ID, NOW)


async def test_names_are_loaded_from_database(db) -> None:
    async with db() as session, session.begin():
        session.add(Tag(name="existing", content="x", created_by=1))
    store = TagStore(db)
    assert await store.names() == {"existing"}


# --- commands ----------------------------------------------------------------------------


async def test_tag_command_never_pings(db) -> None:
    env = build(db)
    await env.cog.store.add("rules", "Read the rules, @everyone <@&123>!", MOD_ID)
    inter = interaction(MEMBER_ID, roles=())
    await Knowledge.tag.callback(env.cog, inter, "Rules")
    args, kwargs = inter.response.send_message.await_args
    assert args == ("Read the rules, @everyone <@&123>!",)
    mentions = kwargs["allowed_mentions"]
    assert (mentions.everyone, mentions.roles, mentions.users) == (False, False, False)


async def test_missing_tag_suggests_similar(db) -> None:
    env = build(db)
    await env.cog.store.add("nmap-basics", "x", MOD_ID)
    with pytest.raises(UserFacingError, match="Similar: nmap-basics"):
        await Knowledge.tag.callback(env.cog, interaction(), "nmap")


async def test_tag_autocomplete(db) -> None:
    env = build(db)
    for name in ("web", "websockets", "nmap"):
        await env.cog.store.add(name, "x", MOD_ID)
    choices = await env.cog.tag_autocomplete(interaction(), "we")
    assert [c.value for c in choices] == ["web", "websockets"]


async def test_add_opens_modal_and_modal_creates_tag(db) -> None:
    env = build(db)
    inter = interaction()
    await Knowledge.add.callback(env.cog, inter, "Burp")
    modal = inter.response.send_modal.await_args.args[0]
    assert isinstance(modal, TagModal)
    assert modal.name == "burp"

    submit = interaction(client=env.bot)
    assert await modal.interaction_check(submit) is True
    modal.content._value = "Burp Suite basics"
    await modal.on_submit(submit)
    assert await env.cog.store.use("burp") == "Burp Suite basics"
    env.bot.modlog.send.assert_awaited_once()


async def test_add_refuses_existing_name(db) -> None:
    env = build(db)
    await env.cog.store.add("burp", "x", MOD_ID)
    with pytest.raises(UserFacingError, match="already exists"):
        await Knowledge.add.callback(env.cog, interaction(), "burp")


async def test_modal_rechecks_staff_level(db) -> None:
    env = build(db)
    modal = TagModal(env.cog, MEMBER_ID, "x", None)
    with pytest.raises(UserFacingError, match="moderator"):
        await modal.interaction_check(interaction(MEMBER_ID, roles=(), client=env.bot))
    assert await modal.interaction_check(interaction(MOD_ID, client=env.bot)) is False


async def test_edit_prefills_and_updates(db) -> None:
    env = build(db)
    await env.cog.store.add("burp", "old", MOD_ID)
    inter = interaction()
    await Knowledge.edit.callback(env.cog, inter, "burp")
    modal = inter.response.send_modal.await_args.args[0]
    assert modal.content.default == "old"
    modal.content._value = "new"
    await modal.on_submit(interaction())
    assert await env.cog.store.use("burp") == "new"


async def test_delete_command(db) -> None:
    env = build(db)
    await env.cog.store.add("burp", "x", MOD_ID)
    await Knowledge.delete.callback(env.cog, interaction(), "burp")
    async with db() as session:
        assert (await session.scalars(select(Tag))).all() == []
    with pytest.raises(UserFacingError, match="no tag"):
        await Knowledge.delete.callback(env.cog, interaction(), "burp")


# --- resources ---------------------------------------------------------------------------

RESOURCES = [
    {
        "name": "Web",
        "links": [
            {"title": "Academy [1]", "url": "https://portswigger.net/web-security"},
            {"title": "OWASP", "url": "https://owasp.org/", "description": "Top 10 *list*"},
        ],
    },
    {"name": "Crypto", "links": [{"title": "Cryptopals", "url": "https://cryptopals.com/"}]},
]


def test_resource_config_validation() -> None:
    config = BotConfig.model_validate({"knowledge": {"resources": RESOURCES}})
    assert find_category(config.knowledge.resources, " web ") is not None
    assert find_category(config.knowledge.resources, "pwn") is None
    bad_url = [{"name": "X", "links": [{"title": "t", "url": "http://insecure.example"}]}]
    with pytest.raises(ValidationError):
        BotConfig.model_validate({"knowledge": {"resources": bad_url}})
    duplicate = [RESOURCES[1], {**RESOURCES[1], "name": "crypto"}]
    with pytest.raises(ValidationError):
        BotConfig.model_validate({"knowledge": {"resources": duplicate}})


async def test_resources_command_lists_links(db) -> None:
    env = build(db, RESOURCES)
    inter = interaction(MEMBER_ID, roles=())
    await Knowledge.resources.callback(env.cog, inter, "web")
    embed = inter.response.send_message.await_args.kwargs["embed"]
    assert embed.title == "Web"
    assert "(https://portswigger.net/web-security)" in embed.description
    assert "Academy \\[1\\]" in embed.description
    assert "Top 10 \\*list\\*" in embed.description


async def test_resources_without_category_lists_categories(db) -> None:
    env = build(db, RESOURCES)
    inter = interaction(MEMBER_ID, roles=())
    await Knowledge.resources.callback(env.cog, inter, None)
    kwargs = inter.response.send_message.await_args.kwargs
    assert kwargs["ephemeral"] is True
    assert "Crypto" in kwargs["embed"].description


async def test_resources_category_autocomplete(db) -> None:
    env = build(db, RESOURCES)
    choices = await env.cog.category_autocomplete(interaction(), "cry")
    assert [c.value for c in choices] == ["Crypto"]
