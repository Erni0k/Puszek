from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from bot.cogs.automod import cog as automod_cog
from bot.cogs.automod import detectors as det
from bot.cogs.automod import get_automod
from bot.cogs.automod.cog import Automod, channel_scope_ids, in_channels
from bot.cogs.automod.native import RULE_PREFIX, desired_rules, sync_rules
from bot.config import BotConfig, NativeAutomodConfig, TicketsConfig
from bot.core.errors import UserFacingError
from bot.db.base import Base, create_engine, create_session_factory

GUILD_ID = 42
OTHER_GUILD = 43
BOT_ID = 99
MOD_ROLE = 100000000000000500
EXEMPT_CHANNEL = 300000000000000009
CATEGORY = 300000000000000100


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


# --- text detectors ----------------------------------------------------------------------


def test_count_emoji() -> None:
    assert det.count_emoji("hi") == 0
    assert det.count_emoji("😀😀 <:pepe:123456789012345678> <a:dance:123456789012345678>") == 4
    assert det.count_emoji("🇵🇱") == 2


def test_caps_spam() -> None:
    assert det.is_caps_spam("THIS IS ALL CAPS SHOUTING", min_letters=15, percent=70)
    assert not det.is_caps_spam("SHORT", min_letters=15, percent=70)
    assert not det.is_caps_spam("This is a normal sentence here", min_letters=15, percent=70)
    # Mentions and links do not count as letters.
    assert not det.is_caps_spam(
        "ok <@123456789012345678> https://EXAMPLE.COM/ABCDEFGHIJ", min_letters=5, percent=70
    )


def test_normalize_text() -> None:
    assert det.normalize_text("  Hello   WORLD ") == det.normalize_text("hello world")


# --- links -------------------------------------------------------------------------------


def test_extract_domains() -> None:
    text = (
        "see https://Sub.Evil.COM/login?x=1 and www.example.org/path, "
        "also steam-gift.ru. Mail jan@mail.com, read README.md and main.py"
    )
    assert det.extract_domains(text) == {"sub.evil.com", "example.org", "steam-gift.ru"}


@pytest.mark.parametrize(
    "text",
    [
        "[free nitro](https://evil.com)",
        "(see https://evil.com)",
        "**https://evil.com**",
        "_https://evil.com_",
        "~~https://evil.com~~",
        "xhttps://evil.com/a",
        "https://evil.com\\@good.example",
        "https://good.example@evil.com/",
        "https://evil%2ecom/",
        "https://%65vil.com",
        "https://evil.com:443/login",
        "https://evil.com.",
        "https://e\u200bvil.com",
        "https://\uff45vil\u3002com",
        "https://log_in.evil.com/",
    ],
)
def test_blocked_domain_cannot_be_disguised(text: str) -> None:
    (found,) = det.blocked_domains(text, {"evil.com"})
    assert found.endswith("evil.com")


def test_link_extraction_is_fast() -> None:
    for text in ("https://" * 500, "https://a" + ".a" * 2000, "discord.com/" + "/." * 2000):
        started = time.perf_counter()
        det.has_link(text)
        assert time.perf_counter() - started < 0.5


def test_extract_domains_ignores_garbage() -> None:
    assert det.extract_domains("http://[::1 broken") == set()
    assert det.extract_domains("e.g. i.e. 3.14") == set()


def test_blocked_domains_match_subdomains_and_respect_allowlist() -> None:
    blocklist = {"evil.com", "phish.net"}
    assert det.blocked_domains("go to https://a.b.evil.com/x", blocklist) == ["a.b.evil.com"]
    assert det.blocked_domains("notevil.com", blocklist) == []
    assert det.blocked_domains("https://evil.com", blocklist, allowlist={"evil.com"}) == []


def test_parse_domain_list_formats() -> None:
    text = "# comment\nevil.com\n\n0.0.0.0 phish.net\nnot a domain!\nWWW.Bad.org # trailing\n"
    assert det.parse_domain_list(text) == {"evil.com", "phish.net", "bad.org"}
    assert det.parse_domain_list('{"domains": ["a.com", 5, "b.org"]}') == {"a.com", "b.org"}
    assert det.parse_domain_list('["c.com"]') == {"c.com"}
    assert det.parse_domain_list("{broken") == set()


def test_extract_invites() -> None:
    text = "join discord.gg/abc123 or https://discord.com/invite/XyZ-9 and discord.gg/abc123"
    assert det.extract_invites(text) == ["abc123", "XyZ-9"]
    assert det.extract_invites("discord.com/channels/1/2") == []


@pytest.mark.parametrize(
    "text",
    [
        "https://discord.gg/%61bc",
        "https://discord.gg//abc",
        "https://discord.com/./invite/abc",
        "https://canary.discord.com/invite/abc",
        "https://discord.com%2finvite%2fabc",
        "https://discord.gg\\abc",
    ],
)
def test_invites_cannot_be_disguised(text: str) -> None:
    assert det.extract_invites(text) == ["abc"]


def test_invite_allowed() -> None:
    kwargs = {"home_guild_id": GUILD_ID, "allowed_guilds": {7}, "allowed_codes": {"ok"}}
    assert det.invite_allowed("x", GUILD_ID, **kwargs)
    assert det.invite_allowed("x", 7, **kwargs)
    assert det.invite_allowed("ok", None, **kwargs)
    assert not det.invite_allowed("x", OTHER_GUILD, **kwargs)
    assert not det.invite_allowed("x", None, **kwargs)


@pytest.mark.parametrize(
    ("name", "blocked"),
    [
        ("setup.exe", True),
        ("photo.jpg.exe", True),
        ("SCRIPT.PS1", True),
        ("trick.lnk.", True),
        ("notes.txt", False),
        ("exe.png", False),
        ("app.json", False),
    ],
)
def test_blocked_attachment(name: str, blocked: bool) -> None:
    extensions = BotConfig().automod.blocked_extensions
    assert det.blocked_attachment(name, extensions) is blocked


# --- trackers ----------------------------------------------------------------------------


def test_rate_limit_window() -> None:
    clock = Clock()
    tracker = det.SpamTracker(clock)
    for i in range(6):
        tracker.add(1, i, 10, f"message {i}")
        clock.now += 1
    assert tracker.check_rate(1, limit=6, window=8) is None
    tracker.add(1, 6, 10, "message 6")
    verdict = tracker.check_rate(1, limit=6, window=8)
    assert verdict is not None and len(verdict.messages) == 7
    # Other users are independent; old messages fall out of the window.
    assert tracker.check_rate(2, limit=6, window=8) is None
    clock.now += 20
    tracker.add(1, 7, 10, "later")
    assert tracker.check_rate(1, limit=6, window=8) is None


def test_duplicates() -> None:
    clock = Clock()
    tracker = det.SpamTracker(clock)
    tracker.add(1, 1, 10, "Buy NOW")
    tracker.add(1, 2, 10, "something else")
    tracker.add(1, 3, 11, "buy   now")
    assert tracker.check_duplicates(1, count=3, window=30) is None
    tracker.add(1, 4, 10, "BUY NOW")
    verdict = tracker.check_duplicates(1, count=3, window=30)
    assert verdict is not None
    assert sorted(m for _, m in verdict.messages) == [1, 3, 4]


def test_cross_channel_compromised_pattern() -> None:
    clock = Clock()
    tracker = det.SpamTracker(clock)
    text = "free nitro https://steam-gift.ru"
    tracker.add(1, 1, 10, text)
    tracker.add(1, 2, 10, text)
    assert tracker.check_cross_channel(1, channels=3, window=10) is None
    clock.now += 3
    tracker.add(1, 3, 11, text)
    assert tracker.check_cross_channel(1, channels=3, window=10) is None
    clock.now += 3
    tracker.add(1, 4, 12, text)
    verdict = tracker.check_cross_channel(1, channels=3, window=10)
    assert verdict is not None and "3 channels" in verdict.reason
    # Too slow: spread over more than the window.
    slow = det.SpamTracker(clock)
    for channel in (10, 11, 12):
        slow.add(1, channel, channel, text)
        clock.now += 6
    assert slow.check_cross_channel(1, channels=3, window=10) is None


def test_recent_actions() -> None:
    clock = Clock()
    recent = det.RecentActions(30, clock)
    assert recent.check_and_mark(1)
    assert not recent.check_and_mark(1)
    clock.now += 31
    assert recent.check_and_mark(1)


# --- Discord AutoMod sync ------------------------------------------------------------------


def test_desired_rules() -> None:
    assert desired_rules(NativeAutomodConfig(), 5) == []
    options = NativeAutomodConfig(
        enabled=True, blocked_words=["*scam*"], allowed_words=["scampi"], presets=["slurs"]
    )
    rules = desired_rules(options, 500)
    names = [r.name for r in rules]
    assert names == [
        f"{RULE_PREFIX}blocked words",
        f"{RULE_PREFIX}word lists",
        f"{RULE_PREFIX}mention spam",
        f"{RULE_PREFIX}spam",
    ]
    assert rules[0].trigger.keyword_filter == ["*scam*"]
    assert rules[0].trigger.allow_list == ["scampi"]
    assert rules[1].trigger.presets.slurs and not rules[1].trigger.presets.profanity
    assert rules[2].trigger.mention_limit == 50  # Discord's maximum


def fake_rule(name: str, creator: int) -> MagicMock:
    rule = MagicMock()
    rule.name = name
    rule.creator_id = creator
    rule.edit = AsyncMock()
    rule.delete = AsyncMock()
    return rule


async def test_sync_rules_creates_updates_deletes() -> None:
    spam = fake_rule(f"{RULE_PREFIX}spam", BOT_ID)
    stale = fake_rule(f"{RULE_PREFIX}blocked words", BOT_ID)
    foreign = fake_rule(f"{RULE_PREFIX}spam lookalike", 1234)
    guild = MagicMock()
    guild.fetch_automod_rules = AsyncMock(return_value=[spam, stale, foreign])
    guild.create_automod_rule = AsyncMock(
        side_effect=discord.HTTPException(MagicMock(status=400), "limit")
    )
    specs = desired_rules(NativeAutomodConfig(enabled=True), 5)
    result = await sync_rules(
        guild, BOT_ID, specs, exempt_roles=[MOD_ROLE], exempt_channels=[], alert_channel_id=77
    )
    assert result.updated == [f"{RULE_PREFIX}spam"]
    assert result.deleted == [f"{RULE_PREFIX}blocked words"]
    assert len(result.failed) == 1 and "mention spam" in result.failed[0]
    foreign.edit.assert_not_awaited()
    foreign.delete.assert_not_awaited()
    kwargs = spam.edit.await_args.kwargs
    assert kwargs["enabled"] is True
    assert [o.id for o in kwargs["exempt_roles"]] == [MOD_ROLE]
    assert len(kwargs["actions"]) == 2  # block + alert


# --- cog -----------------------------------------------------------------------------------


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


SETTINGS = {
    "thresholds.spam_message_count": 6,
    "thresholds.spam_window_seconds": 8,
    "thresholds.max_mentions_per_message": 5,
    "channels.mod_log": None,
}


def make_bot(db, **automod) -> SimpleNamespace:
    config = BotConfig.model_validate(
        {
            "roles": {"moderators": [MOD_ROLE]},
            "automod": {"exempt_channels": [EXEMPT_CHANNEL], **automod},
        }
    )
    return SimpleNamespace(
        db=db,
        config=config,
        home_guild_id=GUILD_ID,
        settings_store=SimpleNamespace(get=SETTINGS.__getitem__),
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        modlog=SimpleNamespace(send=AsyncMock()),
        fetch_invite=AsyncMock(),
        web=SimpleNamespace(get=AsyncMock()),
    )


def make_channel(channel_id: int = 500, category_id: int | None = CATEGORY) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.name = "general"
    channel.category_id = category_id
    channel.delete_messages = AsyncMock()
    return channel


def make_guild(channels: list[MagicMock]) -> MagicMock:
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.owner_id = 1
    guild.me = MagicMock(id=BOT_ID)
    by_id = {c.id: c for c in channels}
    guild.get_channel_or_thread = lambda i: by_id.get(i)
    return guild


def make_member(guild: MagicMock, user_id: int = 7, roles: tuple[int, ...] = ()) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = user_id
    member.bot = False
    member.guild = guild
    member.roles = [SimpleNamespace(id=r) for r in roles]
    member.mention = f"<@{user_id}>"
    member.send = AsyncMock()
    return member


_ids = iter(range(1_000_000, 2_000_000))


def make_message(author, channel, content: str = "hi", attachments=()) -> SimpleNamespace:
    return SimpleNamespace(
        id=next(_ids),
        content=content,
        author=author,
        guild=author.guild,
        channel=channel,
        attachments=[SimpleNamespace(filename=a) for a in attachments],
        webhook_id=None,
        message_snapshots=[],
        poll=None,
    )


@pytest.fixture
def setup(db, monkeypatch):
    clock = Clock()
    bot = make_bot(db)
    cog = Automod(bot, clock=clock)  # type: ignore[arg-type]
    channels = [make_channel(500), make_channel(501), make_channel(502)]
    guild = make_guild(channels)
    member = make_member(guild)
    service = SimpleNamespace(
        timeout=AsyncMock(return_value=SimpleNamespace(case=SimpleNamespace(id=12)))
    )
    monkeypatch.setattr(automod_cog, "get_moderation", lambda _bot: service)
    return SimpleNamespace(
        cog=cog, bot=bot, clock=clock, channels=channels, guild=guild, member=member,
        service=service,
    )  # fmt: skip


def test_channel_scope() -> None:
    thread = SimpleNamespace(id=1, parent_id=2, parent=SimpleNamespace(category_id=3))
    assert channel_scope_ids(thread) == {1, 2, 3}
    assert in_channels(make_channel(10, CATEGORY), [CATEGORY])
    assert not in_channels(make_channel(10, None), [CATEGORY])


async def test_exemptions(setup) -> None:
    cog, guild = setup.cog, setup.guild
    channel = setup.channels[0]
    staff = make_member(guild, 8, roles=(MOD_ROLE,))
    owner = make_member(guild, 1)
    bot_user = make_member(guild, 9)
    bot_user.bot = True
    assert cog.is_exempt(make_message(staff, channel))
    assert cog.is_exempt(make_message(owner, channel))
    assert cog.is_exempt(make_message(bot_user, channel))
    assert cog.is_exempt(make_message(setup.member, make_channel(EXEMPT_CHANNEL)))
    assert not cog.is_exempt(make_message(setup.member, channel))
    hook = make_message(setup.member, channel)
    hook.webhook_id = 5
    assert cog.is_exempt(hook)


async def test_secret_is_deleted_and_explained_without_logging_content(setup) -> None:
    token = "ghp" + "_" + "Z9" * 18
    message = make_message(setup.member, setup.channels[0], f"here {token}")
    await setup.cog.handle(message)
    setup.channels[0].delete_messages.assert_awaited_once()
    dm = setup.member.send.await_args.args[0]
    assert "GitHub token" in dm and token not in dm
    logged = setup.bot.modlog.send.await_args.kwargs
    assert logged["title"] == "Automod: Secret in message"
    assert token not in repr(logged["fields"])
    setup.service.timeout.assert_not_awaited()


@pytest.mark.parametrize("ticket", [True, False])
async def test_ticket_content_stays_out_of_the_mod_log(setup, ticket) -> None:
    tickets = {"category": CATEGORY if ticket else 1}
    setup.bot.config = setup.bot.config.model_copy(update={"tickets": TicketsConfig(**tickets)})
    text = "PLEASE HELP ME I WAS HARASSED BY SOMEONE"
    await setup.cog.handle(make_message(setup.member, setup.channels[0], text))
    logged = repr(setup.bot.modlog.send.await_args.kwargs["fields"])
    assert (text in logged) is not ticket


async def test_secret_check_runs_on_edits(setup) -> None:
    key = "AKIA" + "X" * 16
    before = make_message(setup.member, setup.channels[0], "fine")
    after = make_message(setup.member, setup.channels[0], key)
    await setup.cog.on_message_edit(before, after)
    setup.channels[0].delete_messages.assert_awaited_once()


async def test_edits_of_uncached_messages_are_checked(setup) -> None:
    message = make_message(setup.member, setup.channels[0], "https://evil.com")
    setup.cog.phishing = frozenset({"evil.com"})
    message.edited_at = None  # only an embed was added
    payload = SimpleNamespace(cached_message=None, message=message)
    await setup.cog.on_raw_message_edit(payload)
    message.edited_at = object()
    await setup.cog.on_raw_message_edit(SimpleNamespace(cached_message=object(), message=message))
    setup.service.timeout.assert_not_awaited()
    await setup.cog.on_raw_message_edit(payload)
    setup.service.timeout.assert_awaited_once()


async def test_forwards_and_polls_are_checked(setup) -> None:
    setup.cog.phishing = frozenset({"evil.com"})
    forward = make_message(setup.member, setup.channels[0], "")
    forward.message_snapshots = [
        SimpleNamespace(content="https://evil.com", attachments=[SimpleNamespace(filename="a.exe")])
    ]
    poll = make_message(setup.member, setup.channels[0], "")
    poll.poll = SimpleNamespace(
        question="Nitro?", answers=[SimpleNamespace(text="yes"), SimpleNamespace(text="evil.com/x")]
    )
    assert (await setup.cog.evaluate(forward, edited=True)).rule == "Phishing link"
    assert setup.cog.check_attachments(forward).detail == "a.exe"
    assert (await setup.cog.evaluate(poll, edited=True)).rule == "Phishing link"


async def test_spam_burst_deletes_all_and_times_out_once(setup) -> None:
    cog, channel = setup.cog, setup.channels[0]
    for i in range(6):
        await cog.handle(make_message(setup.member, channel, f"msg {i}"))
    setup.service.timeout.assert_not_awaited()
    await cog.handle(make_message(setup.member, channel, "msg 6"))
    setup.service.timeout.assert_awaited_once()
    args = setup.service.timeout.await_args.args
    assert args[2] is setup.member and args[3].total_seconds() == 600
    assert setup.service.timeout.await_args.kwargs["automatic"] is True
    deleted = channel.delete_messages.await_args.args[0]
    assert len(deleted) == 7
    # A second burst right away is deleted but not punished twice.
    for i in range(7):
        await cog.handle(make_message(setup.member, channel, f"again {i}"))
    assert setup.service.timeout.await_count == 1


async def test_compromised_account_pattern(setup) -> None:
    cog = setup.cog
    text = "Free Nitro for everyone https://dlscord-gift.com/claim"
    for channel in setup.channels:
        await cog.handle(make_message(setup.member, channel, text))
        setup.clock.now += 2
    setup.service.timeout.assert_awaited_once()
    assert setup.service.timeout.await_args.args[3].total_seconds() == 3600
    for channel in setup.channels:
        channel.delete_messages.assert_awaited()
    title = setup.bot.modlog.send.await_args.kwargs["title"]
    assert title == "Automod: Compromised account"


async def test_phishing_domain(setup) -> None:
    await setup.cog.store_phishing({"steam-gift.ru"})
    setup.cog.phishing = frozenset()
    await setup.cog.load_phishing()
    assert setup.cog.phishing == {"steam-gift.ru"}
    message = make_message(setup.member, setup.channels[0], "claim at login.steam-gift.ru/x")
    await setup.cog.handle(message)
    setup.service.timeout.assert_awaited_once()
    assert setup.bot.modlog.send.await_args.kwargs["title"] == "Automod: Phishing link"


async def test_invites(setup) -> None:
    cog, channel = setup.cog, setup.channels[0]
    setup.bot.fetch_invite.return_value = SimpleNamespace(guild=SimpleNamespace(id=GUILD_ID))
    await cog.handle(make_message(setup.member, channel, "discord.gg/home"))
    channel.delete_messages.assert_not_awaited()

    setup.bot.fetch_invite.return_value = SimpleNamespace(guild=SimpleNamespace(id=OTHER_GUILD))
    await cog.handle(make_message(setup.member, channel, "join discord.gg/other"))
    channel.delete_messages.assert_awaited_once()
    # Cached: no second lookup for the same code.
    await cog.handle(make_message(setup.member, channel, "discord.gg/other"))
    assert setup.bot.fetch_invite.await_count == 2

    # Discord unavailable: fail open, the invite stays.
    channel.delete_messages.reset_mock()
    setup.bot.fetch_invite.side_effect = discord.HTTPException(MagicMock(status=500), "down")
    await cog.handle(make_message(setup.member, channel, "discord.gg/unknown"))
    channel.delete_messages.assert_not_awaited()


async def test_repeated_deletions_end_in_a_timeout(setup) -> None:
    for _ in range(5):
        await setup.cog.handle(make_message(setup.member, setup.channels[0], "", ["a.exe"]))
        setup.clock.now += 40
    setup.service.timeout.assert_not_awaited()
    await setup.cog.handle(make_message(setup.member, setup.channels[0], "", ["a.exe"]))
    setup.service.timeout.assert_awaited_once()


async def test_unknown_invites_do_not_grow_the_cache(setup, monkeypatch) -> None:
    monkeypatch.setattr(automod_cog, "INVITE_CACHE_SIZE", 3)
    setup.bot.fetch_invite = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "x"))
    for i in range(10):
        await setup.cog.resolve_invite(f"code{i}")
    assert len(setup.cog.invite_cache) <= 3


async def test_member_text_reposted_by_the_bot_is_checked(setup) -> None:
    setup.cog.phishing = frozenset({"evil.com"})
    setup.bot.fetch_invite = AsyncMock(
        return_value=SimpleNamespace(guild=SimpleNamespace(id=OTHER_GUILD))
    )
    for text, rule in (
        ("ghp" + "_" + "Z9" * 18, "secret in message"),
        ("https://evil.com", "phishing link"),
        ("discord.gg/other", "invite to another server"),
    ):
        with pytest.raises(UserFacingError, match=rule):
            await setup.cog.ensure_postable(text)
    await setup.cog.ensure_postable("More CTF nights: https://ctftime.org")


def test_get_automod(setup) -> None:
    setup.bot.get_cog = {"Automod": setup.cog}.get
    assert get_automod(setup.bot) is setup.cog
    setup.bot.modules = SimpleNamespace(is_enabled_for=lambda obj: False)
    assert get_automod(setup.bot) is None


async def test_dangerous_attachment(setup) -> None:
    cog = setup.cog
    message = make_message(setup.member, setup.channels[0], "", attachments=["cheat.exe"])
    await cog.handle(message)
    setup.channels[0].delete_messages.assert_awaited_once()
    assert "cheat.exe" in setup.member.send.await_args.args[0]


async def test_attachment_allowed_in_configured_channel(db, monkeypatch) -> None:
    bot = make_bot(db, attachment_channels=[777])
    cog = Automod(bot, clock=Clock())  # type: ignore[arg-type]
    channel = make_channel(777)
    member = make_member(make_guild([channel]))
    await cog.handle(make_message(member, channel, "", attachments=["tool.exe"]))
    channel.delete_messages.assert_not_awaited()


async def test_caps_strikes_then_timeout(setup) -> None:
    cog, channel = setup.cog, setup.channels[0]
    await cog.handle(make_message(setup.member, channel, "WHY IS NOBODY ANSWERING ME"))
    channel.delete_messages.assert_awaited_once()
    setup.service.timeout.assert_not_awaited()
    assert "capital" in setup.member.send.await_args.args[0]
    setup.clock.now += 60
    await cog.handle(make_message(setup.member, channel, "HELLO??? ANYONE AT ALL HERE"))
    setup.service.timeout.assert_awaited_once()


async def test_moderation_disabled_still_deletes(setup, monkeypatch) -> None:
    monkeypatch.setattr(automod_cog, "get_moderation", lambda _bot: None)
    text = "x https://dlscord-gift.com"
    for channel in setup.channels:
        await setup.cog.handle(make_message(setup.member, channel, text))
    fields = setup.bot.modlog.send.await_args.kwargs["fields"]
    assert any("moderation module is disabled" in str(value) for _, value, _ in fields)


async def test_disabled_module_does_nothing(setup) -> None:
    setup.bot.modules.is_enabled_for = lambda obj: False
    await setup.cog.handle(make_message(setup.member, setup.channels[0], "AKIA" + "Y" * 16))
    setup.channels[0].delete_messages.assert_not_awaited()


async def test_refresh_phishing(setup) -> None:
    body = b"evil.com\nphish.net\n"
    setup.bot.web.get.return_value = SimpleNamespace(
        ok=True, status=200, text=lambda: body.decode()
    )
    assert await setup.cog.refresh_phishing() == 2
    assert setup.cog.phishing == {"evil.com", "phish.net"}

    setup.bot.web.get.return_value = SimpleNamespace(ok=True, status=200, text=lambda: "")
    with pytest.raises(UserFacingError):
        await setup.cog.refresh_phishing()
    assert setup.cog.phishing == {"evil.com", "phish.net"}  # old list kept

    setup.bot.web.get.side_effect = TimeoutError()
    with pytest.raises(UserFacingError):
        await setup.cog.refresh_phishing()


def test_config_validation() -> None:
    config = BotConfig.model_validate(
        {"automod": {"blocked_extensions": ["EXE", ".Scr"], "blocked_domains": ["Evil.COM."]}}
    )
    assert config.automod.blocked_extensions == [".exe", ".scr"]
    assert config.automod.blocked_domains == ["evil.com"]
    for bad in (
        {"blocked_extensions": [".e x e"]},
        {"blocked_domains": ["*.evil.com"]},
        {"allowed_invite_codes": ["bad code"]},
        {"phishing_list_url": "http://example.com/list.txt"},
        {"native": {"blocked_words": [""]}},
    ):
        with pytest.raises(ValueError):
            BotConfig.model_validate({"automod": bad})
