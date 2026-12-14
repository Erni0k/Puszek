from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import func, select

from bot.cogs.logging import formatting as fmt
from bot.cogs.logging.cog import Logging, purge_expired, store_entry
from bot.cogs.logging.models import LogEvent
from bot.config import BotConfig, LoggingConfig, TicketsConfig
from bot.core.modlog import LogChannel
from bot.db.base import Base, create_engine, create_session_factory
from bot.utils.embeds import ZWSP, make_embed

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
GUILD_ID = 42


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


def make_user(user_id: int = 1, name: str = "alice", *, bot: bool = False) -> MagicMock:
    user = MagicMock(spec=discord.Member)
    user.id = user_id
    user.bot = bot
    user.__str__.return_value = name
    user.created_at = NOW - timedelta(days=400)
    user.joined_at = NOW - timedelta(days=30)
    user.nick = None
    user.roles = []
    user.timed_out_until = None
    user.guild = SimpleNamespace(id=GUILD_ID, member_count=100)
    return user


def make_channel(channel_id: int = 500, **attrs) -> SimpleNamespace:
    return SimpleNamespace(**{"id": channel_id, "parent_id": None, "category_id": None, **attrs})


def make_message(content: str = "hello", *, author=None, channel=None, attachments=()) -> MagicMock:
    message = MagicMock(spec=discord.Message)
    message.id = 900
    message.content = content
    message.author = author or make_user()
    message.channel = channel or make_channel()
    message.attachments = list(attachments)
    message.created_at = NOW - timedelta(minutes=5)
    message.jump_url = "https://discord.com/channels/42/500/900"
    message.guild = SimpleNamespace(id=GUILD_ID)
    return message


def make_role(role_id: int, position: int, *, default: bool = False, perms=None) -> MagicMock:
    role = MagicMock(spec=discord.Role)
    role.id = role_id
    role.name = f"role{role_id}"
    role.position = position
    role.is_default.return_value = default
    role.permissions = perms or discord.Permissions.none()
    role.colour = discord.Colour.default()
    role.hoist = False
    role.mentionable = False
    return role


def fields_of(entry: fmt.LogEntry) -> dict[str, str]:
    return {str(f[0]): str(f[1]) for f in entry.fields}


def render(entry: fmt.LogEntry) -> discord.Embed:
    return make_embed(entry.title, entry.description, fields=entry.fields)


# --- message log -------------------------------------------------------------------------


def test_message_edit_entry() -> None:
    before = make_message("old text")
    after = make_message("@everyone new **text**")
    entry = fmt.message_edit_entry(before, after)
    assert entry is not None
    assert entry.channel is LogChannel.MESSAGE
    assert entry.kind == "message_edit"
    assert fields_of(entry) == {"Before": "old text", "After": "@everyone new **text**"}
    assert entry.subject_id == 1 and entry.channel_id == 500
    embed = render(entry)
    after_value = embed.fields[1].value
    assert "@everyone" not in after_value and "\\*\\*text\\*\\*" in after_value
    assert "<#500>" in embed.description
    assert after.jump_url in embed.description


def test_message_edit_without_text_change_is_skipped() -> None:
    assert fmt.message_edit_entry(make_message("same"), make_message("same")) is None


def test_message_edit_to_empty_text() -> None:
    entry = fmt.message_edit_entry(make_message("text"), make_message(""))
    assert fields_of(entry)["After"] == fmt.NO_TEXT


def test_message_delete_entry_with_attachments() -> None:
    attachment = SimpleNamespace(filename="exploit.py", size=1234)
    message = make_message("bye", attachments=[attachment])
    entry = fmt.message_delete_entry(message)
    assert entry.title == "Message deleted"
    assert entry.description == "bye"
    fields = fields_of(entry)
    assert fields["Author"] == "<@1> (alice)"
    assert fields["Channel"] == "<#500>"
    assert fields["Attachments"] == "exploit.py (1234 bytes)"
    assert entry.user is message.author


def test_message_delete_escapes_author_name() -> None:
    message = make_message(author=make_user(name="**evil**@here"))
    assert "@here" not in fields_of(fmt.message_delete_entry(message))["Author"]


def test_bulk_delete_entry_builds_text_file() -> None:
    channel = make_channel()
    first = make_message("first")
    first.created_at = NOW - timedelta(minutes=10)
    second = make_message("second", attachments=[SimpleNamespace(filename="a.png", size=5)])
    entry = fmt.bulk_delete_entry(channel, [second, first], total=5, now=NOW)
    filename, text = entry.attachment
    assert filename == "deleted-messages-500-20261207-120000.txt"
    assert text.index("first") < text.index("second")
    assert "alice (1): first" in text
    assert "attachment: a.png (5 bytes)" in text
    assert "5 messages deleted" in entry.description
    assert "2 in the attached file" in entry.description
    assert "--- deleted-messages-500" in entry.to_text()


def test_bulk_delete_without_cached_messages() -> None:
    entry = fmt.bulk_delete_entry(make_channel(), [], total=3, now=NOW)
    assert "no cached messages" in entry.attachment[1]


# --- ignore rules ------------------------------------------------------------------------


@pytest.mark.parametrize("ignore_bots", [True, False])
def test_ignore_bots(ignore_bots) -> None:
    config = BotConfig.model_validate({"logging": {"ignore_bots": ignore_bots}})
    cog = Logging(SimpleNamespace(config=config))
    assert cog.ignored_message(make_message(author=make_user(bot=True))) is ignore_bots
    assert not cog.ignored_message(make_message(author=make_user()))


@pytest.mark.parametrize(
    "channel",
    [
        make_channel(700),
        make_channel(501, parent_id=700),  # thread in an ignored channel
        make_channel(502, category_id=700),  # channel in an ignored category
        make_channel(503, parent_id=600, parent=SimpleNamespace(category_id=700)),
    ],
)
def test_ignored_channels(channel) -> None:
    assert fmt.is_ignored_channel(channel, [700])
    assert not fmt.is_ignored_channel(channel, [999])


# --- member log --------------------------------------------------------------------------


def test_member_join_entry() -> None:
    member = make_user()
    entry = fmt.member_join_entry(member, NOW)
    fields = fields_of(entry)
    assert entry.channel is LogChannel.MEMBER
    assert fields["Account age"] == "400d 0h 0m 0s"
    assert fields["Member count"] == "100"
    assert entry.colour == fmt.Colour.SUCCESS


def test_member_join_flags_new_account() -> None:
    member = make_user()
    member.created_at = NOW - timedelta(hours=2)
    entry = fmt.member_join_entry(member, NOW)
    assert fields_of(entry)["Account age"] == "2h 0m 0s (new account)"
    assert entry.colour == fmt.Colour.WARNING


def test_member_leave_entry_lists_roles_without_everyone() -> None:
    member = make_user()
    member.roles = [make_role(GUILD_ID, 0, default=True), make_role(10, 1), make_role(11, 2)]
    fields = fields_of(fmt.member_leave_entry(member, NOW))
    assert fields["Roles"] == "<@&11>, <@&10>"
    assert fields["Time on server"].startswith("30d")


def test_member_update_nick() -> None:
    before, after = make_user(), make_user()
    after.nick = "@everyone"
    [(entry, action)] = fmt.member_update_entries(before, after, NOW)
    assert entry.kind == "member_nick"
    assert action is discord.AuditLogAction.member_update
    assert fields_of(entry)["Before"] == fmt.NONE_TEXT
    assert "@everyone" not in render(entry).fields[2].value


def test_member_update_roles() -> None:
    kept, gone, new = make_role(10, 1), make_role(11, 2), make_role(12, 3)
    before, after = make_user(), make_user()
    before.roles = [kept, gone]
    after.roles = [kept, new]
    [(entry, action)] = fmt.member_update_entries(before, after, NOW)
    assert action is discord.AuditLogAction.member_role_update
    fields = fields_of(entry)
    assert fields["Added"] == "<@&12>"
    assert fields["Removed"] == "<@&11>"


def test_member_update_timeout_and_removal() -> None:
    before, after = make_user(), make_user()
    after.timed_out_until = NOW + timedelta(hours=1)
    [(entry, _)] = fmt.member_update_entries(before, after, NOW)
    assert entry.kind == "member_timeout"
    assert fields_of(entry)["Duration"] == "1h 0m 0s"

    [(entry, _)] = fmt.member_update_entries(after, before, NOW)
    assert entry.kind == "member_timeout_removed"


def test_member_update_without_changes() -> None:
    assert fmt.member_update_entries(make_user(), make_user(), NOW) == []


# --- server log --------------------------------------------------------------------------


def make_guild_channel(**attrs) -> SimpleNamespace:
    base = {
        "id": 500,
        "name": "general",
        "topic": None,
        "category": None,
        "nsfw": False,
        "slowmode_delay": 0,
        "position": 1,
        "overwrites": {},
        "type": discord.ChannelType.text,
    }
    base.update(attrs)
    return SimpleNamespace(**base)


def test_channel_create_and_delete() -> None:
    channel = make_guild_channel(name="**secret**")
    created = fmt.channel_create_entry(channel)
    assert created.channel is LogChannel.SERVER
    assert fields_of(created) == {"Channel": "<#500>", "Type": "text"}
    deleted = fmt.channel_delete_entry(channel)
    assert fields_of(deleted)["Channel"] == "\\#\\*\\*secret\\*\\* (`500`)"


def test_channel_update_position_only_is_skipped() -> None:
    assert fmt.channel_update_entry(make_guild_channel(), make_guild_channel(position=5)) is None


def test_channel_update_name_and_topic() -> None:
    before = make_guild_channel()
    after = make_guild_channel(name="announcements", topic="news")
    entry, actions = fmt.channel_update_entry(before, after)
    fields = fields_of(entry)
    assert fields["Name before"] == "general"
    assert fields["Name after"] == "announcements"
    assert fields["Topic before"] == fmt.NONE_TEXT
    assert actions == {discord.AuditLogAction.channel_update}


def test_channel_update_permission_overwrites() -> None:
    everyone = make_role(GUILD_ID, 0, default=True)
    mods = make_role(10, 5)
    before = make_guild_channel(
        overwrites={everyone: discord.PermissionOverwrite(send_messages=True)}
    )
    after = make_guild_channel(
        overwrites={
            everyone: discord.PermissionOverwrite(send_messages=False, view_channel=False),
            mods: discord.PermissionOverwrite(manage_messages=True),
        }
    )
    entry, actions = fmt.channel_update_entry(before, after)
    assert entry.title == "Channel permissions updated"
    assert discord.AuditLogAction.overwrite_update in actions
    values = {str(name): str(value) for name, value, *_ in entry.fields}
    assert "Send Messages: allow → deny" in values["Overwrite changed"]
    assert "View Channel: inherit → deny" in values["Overwrite changed"]
    assert values["Overwrite added"].startswith("<@&10>")
    assert "Manage Messages: inherit → allow" in values["Overwrite added"]


def test_overwrite_removed() -> None:
    member = make_user(7)
    fields = fmt.overwrite_changes({member: discord.PermissionOverwrite(view_channel=True)}, {})
    [(label, value)] = fields
    assert label == "Overwrite removed"
    assert value.startswith("<@7>")


def test_role_create_and_delete() -> None:
    role = make_role(10, 1, perms=discord.Permissions(kick_members=True, ban_members=True))
    fields = fields_of(fmt.role_create_entry(role))
    assert fields["Permissions"] == "Kick Members, Ban Members"
    assert fields_of(fmt.role_delete_entry(role))["Role"] == f"@{ZWSP}role10 (`10`)"


def test_role_update_permissions() -> None:
    before = make_role(10, 1, perms=discord.Permissions(kick_members=True))
    after = make_role(10, 1, perms=discord.Permissions(administrator=True))
    after.name = "Admins"
    entry = fmt.role_update_entry(before, after)
    fields = fields_of(entry)
    assert entry.title == "Role permissions updated"
    assert fields["Permissions granted"] == "Administrator"
    assert fields["Permissions revoked"] == "Kick Members"
    assert fields["Name after"] == "Admins"


def test_role_update_position_only_is_skipped() -> None:
    before, after = make_role(10, 1), make_role(10, 1)
    after.position = 4
    assert fmt.role_update_entry(before, after) is None


def test_webhook_bot_and_integration_entries() -> None:
    webhook = fmt.webhook_create_entry(make_channel(), "Spy hook")
    assert fields_of(webhook) == {"Name": "Spy hook", "Channel": "<#500>"}

    bot = make_user(5, "helper", bot=True)
    bot.public_flags = SimpleNamespace(verified_bot=False)
    assert fields_of(fmt.bot_added_entry(bot))["Verified"] == "no"

    integration = SimpleNamespace(name="GitHub", type="discord", user=make_user(3, "bob"))
    entry = fmt.integration_create_entry(integration)
    assert entry.actor_id == 3
    assert fields_of(entry)["By"] == "<@3> (bob)"
    assert fields_of(fmt.integration_delete_entry(1, None)) == {"Integration ID": "`1`"}


# --- audit log ---------------------------------------------------------------------------


def make_audit(entry_id, action, target_id, age_seconds, channel_id=None) -> SimpleNamespace:
    return SimpleNamespace(
        id=entry_id,
        action=action,
        target=SimpleNamespace(id=target_id),
        created_at=NOW - timedelta(seconds=age_seconds),
        after=SimpleNamespace(channel=SimpleNamespace(id=channel_id)),
        user=make_user(entry_id),
    )


def test_match_audit_entry() -> None:
    A = discord.AuditLogAction
    entries = [
        make_audit(1, A.channel_delete, 500, 2),
        make_audit(2, A.channel_create, 501, 2),
        make_audit(3, A.channel_create, 500, 120),  # too old
        make_audit(4, A.channel_create, 500, 5),
        make_audit(5, A.channel_create, 500, 1),
    ]
    match = fmt.match_audit_entry(entries, [A.channel_create], NOW, target_id=500)
    assert match.id == 5
    match = fmt.match_audit_entry(entries, [A.channel_create], NOW, target_id=500, skip_ids=[5])
    assert match.id == 4
    assert fmt.match_audit_entry(entries, [A.role_create], NOW, target_id=500) is None


def test_match_audit_entry_by_channel() -> None:
    A = discord.AuditLogAction
    entries = [make_audit(1, A.webhook_create, 77, 1, channel_id=600)]
    assert fmt.match_audit_entry(entries, [A.webhook_create], NOW, channel_id=600).id == 1
    assert fmt.match_audit_entry(entries, [A.webhook_create], NOW, channel_id=601) is None


def test_with_actor() -> None:
    entry = fmt.role_delete_entry(make_role(10, 1))
    assert fmt.with_actor(entry, None) is entry
    updated = fmt.with_actor(entry, make_user(9, "mod"))
    assert updated.actor_id == 9
    assert fields_of(updated)["By"] == "<@9> (mod)"


def test_to_text() -> None:
    entry = fmt.message_delete_entry(make_message("secret"))
    text = entry.to_text()
    assert text.startswith("Message deleted\nUser: alice (1)\nsecret")
    assert "Channel: <#500>" in text


# --- storage and retention ---------------------------------------------------------------


async def count_events(db) -> int:
    async with db() as session:
        return await session.scalar(select(func.count()).select_from(LogEvent))


async def test_store_entry(db) -> None:
    entry = fmt.message_delete_entry(make_message("secret"))
    await store_entry(db, entry, GUILD_ID, now=NOW)
    async with db() as session:
        event = await session.scalar(select(LogEvent))
    assert event.kind == "message_delete"
    assert event.log_channel == "message_log"
    assert event.subject_id == 1
    assert event.channel_id == 500
    assert "secret" in event.content


async def test_purge_expired_keeps_recent_events(db) -> None:
    entry = fmt.role_delete_entry(make_role(10, 1))
    for age in (0, 89, 91, 365):
        await store_entry(db, entry, GUILD_ID, now=NOW - timedelta(days=age))
    assert await purge_expired(db, days=90, now=NOW) == 2
    assert await count_events(db) == 2
    assert await purge_expired(db, days=90, now=NOW) == 0
    assert await purge_expired(db, days=1, now=NOW) == 1


# --- cog wiring --------------------------------------------------------------------------


def make_cog(db, *, enabled: bool = True, **options) -> Logging:
    bot = MagicMock()
    bot.home_guild_id = GUILD_ID
    bot.config = BotConfig(logging=LoggingConfig(**options))
    bot.modules.is_enabled_for.return_value = enabled
    bot.modlog.send = AsyncMock()
    bot.db = db
    return Logging(bot)


async def test_message_delete_is_posted_and_stored(db) -> None:
    cog = make_cog(db)
    await cog.on_message_delete(make_message("gone"))
    kwargs = cog.bot.modlog.send.await_args.kwargs
    assert cog.bot.modlog.send.await_args.args == (LogChannel.MESSAGE,)
    assert kwargs["title"] == "Message deleted"
    assert kwargs["file"] is None
    assert await count_events(db) == 1


async def test_ticket_messages_are_not_logged(db) -> None:
    cog = make_cog(db)
    cog.bot.config = BotConfig(tickets=TicketsConfig(category=77))
    ticket = make_channel(category_id=77)
    await cog.on_message_delete(make_message("gone", channel=ticket))
    await cog.on_message_edit(make_message("a", channel=ticket), make_message("b", channel=ticket))
    cog.bot.get_guild.return_value = MagicMock(
        id=GUILD_ID, get_channel_or_thread=lambda _id: ticket
    )
    await cog.on_raw_bulk_message_delete(
        SimpleNamespace(guild_id=GUILD_ID, channel_id=500, cached_messages=[], message_ids={1, 2})
    )
    cog.bot.modlog.send.assert_not_awaited()
    assert await count_events(db) == 0


@pytest.mark.parametrize(
    ("options", "enabled", "guild_id", "bot_author"),
    [
        ({}, False, GUILD_ID, False),  # module disabled
        ({}, True, 7, False),  # foreign guild
        ({}, True, GUILD_ID, True),  # bot author
        ({"ignored_channels": [500]}, True, GUILD_ID, False),
    ],
)
async def test_message_delete_skipped(db, options, enabled, guild_id, bot_author) -> None:
    cog = make_cog(db, enabled=enabled, **options)
    message = make_message(author=make_user(bot=bot_author))
    message.guild = SimpleNamespace(id=guild_id)
    await cog.on_message_delete(message)
    cog.bot.modlog.send.assert_not_awaited()
    assert await count_events(db) == 0


async def test_bulk_delete_sends_text_file(db) -> None:
    cog = make_cog(db)
    channel = make_channel()
    guild = SimpleNamespace(id=GUILD_ID, get_channel_or_thread=lambda _id: channel)
    cog.bot.get_guild.return_value = guild
    bot_message = make_message("bot spam", author=make_user(2, "botty", bot=True))
    payload = SimpleNamespace(
        guild_id=GUILD_ID,
        channel_id=500,
        message_ids={1, 2, 3},
        cached_messages=[make_message("one"), bot_message],
    )
    await cog.on_raw_bulk_message_delete(payload)
    file = cog.bot.modlog.send.await_args.kwargs["file"]
    assert isinstance(file, discord.File)
    content = file.fp.read().decode("utf-8")
    assert "one" in content and "bot spam" not in content
    assert await count_events(db) == 1


async def test_bot_join_goes_to_server_log_only(db) -> None:
    cog = make_cog(db)
    cog.find_audit_entry = AsyncMock(return_value=None)
    member = make_user(5, "helper", bot=True)
    member.public_flags = SimpleNamespace(verified_bot=True)
    await cog.on_member_join(member)
    [call] = cog.bot.modlog.send.await_args_list
    assert call.args == (LogChannel.SERVER,)
    assert call.kwargs["title"] == "Bot added"


async def test_member_update_adds_actor_from_audit_log(db) -> None:
    cog = make_cog(db)
    moderator = make_user(9, "mod")
    cog.find_audit_entry = AsyncMock(return_value=SimpleNamespace(user=moderator))
    before, after = make_user(), make_user()
    after.timed_out_until = discord.utils.utcnow() + timedelta(hours=1)
    await cog.on_member_update(before, after)
    fields = cog.bot.modlog.send.await_args.kwargs["fields"]
    assert ("By", "<@9> (mod)") in [(n, str(v)) for n, v, *_ in fields]
    async with db() as session:
        event = await session.scalar(select(LogEvent))
    assert event.actor_id == 9
    assert event.kind == "member_timeout"


async def test_find_audit_entry_without_permission(db) -> None:
    cog = make_cog(db)
    guild = MagicMock()
    guild.me.guild_permissions.view_audit_log = False
    assert await cog.find_audit_entry(guild, [discord.AuditLogAction.role_create]) is None
    guild.audit_logs.assert_not_called()


def test_logging_config_defaults() -> None:
    config = BotConfig()
    assert config.logging.retention_days == 90
    assert config.logging.ignore_bots is True
    assert config.logging.ignored_channels == []
