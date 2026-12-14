from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from multidict import CIMultiDict, CIMultiDictProxy
from pydantic import SecretStr, ValidationError
from yarl import URL

from bot.cogs.feeds.cog import KEV_SOURCE, NVD_API_URL, Feeds, rss_source
from bot.cogs.feeds.formatting import cve_embed, kev_embed, news_embed
from bot.cogs.feeds.parsing import (
    CveDetails,
    FeedEntry,
    KevEntry,
    clean_text,
    keyword_matches,
    match_subscriptions,
    normalize_cve_id,
    normalize_keyword,
    parse_feed,
    parse_kev,
    parse_nvd,
    select_new,
)
from bot.cogs.feeds.store import SEEN_RETENTION, FeedStore
from bot.config import BotConfig
from bot.core.errors import UserFacingError
from bot.core.http import HttpResponse
from bot.db.base import Base, create_engine, create_session_factory

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "feeds"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
GUILD_ID = 42
NEWS_ID = 500
ALERTS_ID = 501
FEED_URL = "https://news.example.com/feed"
KEV_URL = "https://www.cisa.gov/kev.json"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def response(body: bytes, status: int = 200) -> HttpResponse:
    return HttpResponse(
        status=status, url=URL(FEED_URL), headers=CIMultiDictProxy(CIMultiDict()), body=body
    )


def rss(*items: tuple[str, str]) -> bytes:
    """A feed with ``(guid, title)`` items, newest first."""
    body = "".join(
        f"<item><title>{title}</title><link>https://news.example.com/{guid}</link>"
        f"<guid isPermaLink='false'>{guid}</guid></item>"
        for guid, title in items
    )
    return f"<?xml version='1.0'?><rss version='2.0'><channel>{body}</channel></rss>".encode()


def kev(*entries: dict) -> bytes:
    return json.dumps({"vulnerabilities": list(entries)}).encode()


def kev_item(cve_id: str, vendor: str = "Acme", product: str = "Widget", day: str = "2026-12-09"):
    return {
        "cveID": cve_id,
        "vendorProject": vendor,
        "product": product,
        "vulnerabilityName": f"{vendor} {product} bug",
        "dateAdded": day,
        "shortDescription": "Something bad.",
        "requiredAction": "Patch.",
        "dueDate": "2026-12-30",
        "knownRansomwareCampaignUse": "Unknown",
    }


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


def make_channel(channel_id: int) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.send = AsyncMock()
    return channel


def build(db, *, api_key: str | None = None, channels: bool = True) -> SimpleNamespace:
    config = BotConfig.model_validate(
        {
            "feeds": {
                "rss": [{"name": "Example", "url": FEED_URL}],
                "max_entries_per_feed": 2,
                "kev_url": KEV_URL,
                "max_kev_per_check": 5,
            },
            "http": {"allowed_domains": ["www.cisa.gov", "services.nvd.nist.gov"]},
        }
    )
    news = make_channel(NEWS_ID)
    alerts = make_channel(ALERTS_ID)
    settings = {"channels.news": NEWS_ID, "channels.cve_alerts": ALERTS_ID} if channels else {}
    members: dict[int, MagicMock] = {}
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.get_member.side_effect = members.get
    bot = SimpleNamespace(
        db=db,
        config=config,
        settings=SimpleNamespace(nvd_api_key=SecretStr(api_key) if api_key else None),
        settings_store=SimpleNamespace(get=settings.get),
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        web=SimpleNamespace(get=AsyncMock()),
        home_guild_id=GUILD_ID,
        get_channel={NEWS_ID: news, ALERTS_ID: alerts}.get,
        get_guild={GUILD_ID: guild}.get,
    )
    clock = Clock()
    cog = Feeds(bot, clock=clock)
    return SimpleNamespace(
        bot=bot, cog=cog, news=news, alerts=alerts, guild=guild, members=members, clock=clock
    )


def add_member(env: SimpleNamespace, user_id: int) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = user_id
    member.send = AsyncMock()
    env.members[user_id] = member
    return member


def interaction() -> MagicMock:
    inter = MagicMock(spec=discord.Interaction)
    inter.user = SimpleNamespace(id=10)
    inter.response = MagicMock()
    inter.response.defer = AsyncMock()
    inter.response.send_message = AsyncMock()
    inter.followup = SimpleNamespace(send=AsyncMock())
    return inter


# --- RSS parsing -------------------------------------------------------------------------


def test_parse_rss_fixture() -> None:
    entries = parse_feed(fixture("rss.xml"))
    assert [e.key for e in entries] == [
        "news-1003",
        "https://news.example.com/middle",
        "news-1001",
    ]
    newest = entries[0]
    assert newest.title == "Newest: critical bug in FooServer"
    assert newest.summary == "Patch now & check your logs. @everyone more"
    assert newest.url == "https://news.example.com/newest"
    assert newest.published == datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def test_parse_rss_drops_unsafe_links() -> None:
    oldest = parse_feed(fixture("rss.xml"))[-1]
    assert oldest.key == "news-1001"
    assert oldest.url is None


def test_parse_atom_fixture() -> None:
    entries = parse_feed(fixture("atom.xml"))
    assert [e.key for e in entries] == ["urn:uuid:advisory-2", "urn:uuid:advisory-1"]
    assert entries[1].url == "https://advisories.example.com/1"
    assert entries[1].summary == "First summary."


def test_parse_invalid_feed() -> None:
    with pytest.raises(ValueError):
        parse_feed(b"this is not a feed <<<")


def entry(key: str) -> FeedEntry:
    return FeedEntry(key=key, title=key, url=None, summary="", published=None)


def test_select_new_is_oldest_first_and_limited() -> None:
    items = [entry("d"), entry("c"), entry("b"), entry("a")]
    assert [e.key for e in select_new(items, {"a"}, limit=2)] == ["b", "c"]
    assert [e.key for e in select_new(items, {"a", "b", "c", "d"}, limit=5)] == []


def test_select_new_skips_duplicates_in_feed() -> None:
    items = [entry("b"), entry("a"), entry("b")]
    assert [e.key for e in select_new(items, set(), limit=5)] == ["b", "a"]


# --- KEV parsing -------------------------------------------------------------------------


def test_parse_kev_fixture() -> None:
    entries = parse_kev(json.loads(fixture("kev.json")))
    assert [e.cve_id for e in entries] == ["CVE-2026-23871", "CVE-2026-52910", "CVE-2026-142748"]
    whatsapp = entries[0]
    assert whatsapp.vendor == "Meta Platforms"
    assert whatsapp.product == "WhatsApp"
    assert whatsapp.cwes == ("CWE-20",)
    assert whatsapp.date_added == "2026-12-09"


def test_parse_kev_sorts_newest_first_and_skips_bad_ids() -> None:
    data = {
        "vulnerabilities": [
            kev_item("CVE-2020-0001", day="2020-01-01"),
            kev_item("not-a-cve"),
            kev_item("CVE-2026-0002", day="2026-12-01"),
        ]
    }
    assert [e.cve_id for e in parse_kev(data)] == ["CVE-2026-0002", "CVE-2020-0001"]


@pytest.mark.parametrize("data", [[], {}, {"vulnerabilities": "x"}])
def test_parse_kev_rejects_wrong_shape(data) -> None:
    with pytest.raises(ValueError):
        parse_kev(data)


# --- CVE IDs and keywords ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CVE-2021-44228", "CVE-2021-44228"),
        (" cve-2021-44228 ", "CVE-2021-44228"),
        ("CVE-2026-1234567", "CVE-2026-1234567"),
    ],
)
def test_normalize_cve_id(raw: str, expected: str) -> None:
    assert normalize_cve_id(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["CVE-2021-123", "CVE-21-44228", "2021-44228", "CVE-2021-44228x", "CVE-1990-1234", ""],
)
def test_normalize_cve_id_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_cve_id(raw)


def test_normalize_keyword() -> None:
    assert normalize_keyword("  Microsoft   Exchange ") == "microsoft exchange"
    for bad in ("a", "--", "x" * 51):
        with pytest.raises(ValueError):
            normalize_keyword(bad)


def test_keyword_matches_whole_words() -> None:
    assert keyword_matches("ios", "Apple iOS and iPadOS")
    assert not keyword_matches("ios", "Dell BIOS")
    assert keyword_matches(".net", "Microsoft .NET Framework")
    assert keyword_matches("microsoft exchange", "Microsoft Exchange Server")


def test_match_subscriptions() -> None:
    entries = parse_kev(json.loads(fixture("kev.json")))
    matches = match_subscriptions(entries, [(1, "whatsapp"), (1, "linux"), (2, "fortinet")])
    assert [e.cve_id for e in matches[1]] == ["CVE-2026-23871", "CVE-2026-52910"]
    assert 2 not in matches


# --- NVD parsing -------------------------------------------------------------------------


def test_parse_nvd_fixture() -> None:
    details = parse_nvd(json.loads(fixture("nvd_cve.json")))
    assert details is not None
    assert details.cve_id == "CVE-2021-44228"
    assert details.score == 10.0
    assert details.severity == "CRITICAL"
    assert details.cvss_version == "3.1"
    assert details.vector == "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"
    assert details.cwes == ["CWE-20", "CWE-400", "CWE-502", "CWE-917"]
    assert details.kev_added == "2021-12-10"
    assert details.published == "2021-12-10"
    assert details.description.startswith("Apache Log4j2")
    assert 0 < len(details.references) <= 5


def test_parse_nvd_empty_result() -> None:
    assert parse_nvd(json.loads(fixture("nvd_empty.json"))) is None


def test_parse_nvd_rejects_wrong_shape() -> None:
    with pytest.raises(ValueError):
        parse_nvd({"message": "error"})


def test_cve_details_round_trip() -> None:
    details = parse_nvd(json.loads(fixture("nvd_cve.json")))
    assert details is not None
    assert CveDetails.from_dict(json.loads(json.dumps(details.to_dict()))) == details


# --- embeds ------------------------------------------------------------------------------


def test_news_embed_escapes_feed_text() -> None:
    newest = parse_feed(fixture("rss.xml"))[0]
    embed = news_embed("Example", newest)
    assert "@everyone" not in (embed.description or "")
    assert embed.url == "https://news.example.com/newest"
    assert embed.footer.text == "Example"


def test_kev_and_cve_embeds_link_to_nvd() -> None:
    kev_entry = parse_kev(json.loads(fixture("kev.json")))[0]
    assert kev_embed(kev_entry).url == "https://nvd.nist.gov/vuln/detail/CVE-2026-23871"
    details = parse_nvd(json.loads(fixture("nvd_cve.json")))
    assert details is not None
    embed = cve_embed(details)
    assert embed.title == "CVE-2021-44228"
    assert any(f.name == "CISA KEV" for f in embed.fields)


# --- config ------------------------------------------------------------------------------


def test_feed_config_rejects_http_and_duplicate_names() -> None:
    with pytest.raises(ValidationError):
        BotConfig.model_validate({"feeds": {"rss": [{"name": "A", "url": "http://a.pl/feed"}]}})
    with pytest.raises(ValidationError):
        BotConfig.model_validate(
            {
                "feeds": {
                    "rss": [
                        {"name": "A", "url": "https://a.pl/feed"},
                        {"name": "a", "url": "https://b.pl/feed"},
                    ]
                }
            }
        )


def test_default_feed_hosts_are_allowed() -> None:
    env_config = BotConfig()
    bot = SimpleNamespace(config=env_config, db=None, settings=SimpleNamespace(nvd_api_key=None))
    assert Feeds(bot).disallowed_urls() == []


def test_disallowed_urls_lists_missing_hosts(db) -> None:
    env = build(db)
    assert env.cog.disallowed_urls() == [FEED_URL]


# --- RSS checks --------------------------------------------------------------------------


async def test_first_rss_check_only_remembers_entries(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(rss(("b", "B"), ("a", "A")))
    assert await env.cog.check_rss() == 0
    env.news.send.assert_not_awaited()
    assert await env.cog.store.seen_keys(rss_source("Example")) == {"a", "b"}


async def test_rss_posts_only_new_entries_up_to_limit(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(rss(("a", "A")))
    await env.cog.check_rss()
    env.bot.web.get.return_value = response(rss(("d", "D"), ("c", "C"), ("b", "B"), ("a", "A")))

    assert await env.cog.check_rss() == 2
    titles = [call.kwargs["embed"].title for call in env.news.send.await_args_list]
    assert titles == ["B", "C"]
    assert env.news.send.await_args.kwargs["allowed_mentions"].everyone is False

    env.news.send.reset_mock()
    assert await env.cog.check_rss() == 1
    assert env.news.send.await_args.kwargs["embed"].title == "D"
    assert await env.cog.check_rss() == 0


async def test_rss_entry_is_not_marked_seen_when_posting_fails(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(rss(("a", "A")))
    await env.cog.check_rss()
    env.bot.web.get.return_value = response(rss(("b", "B"), ("a", "A")))
    env.news.send.side_effect = discord.HTTPException(MagicMock(status=403), "no access")

    assert await env.cog.check_rss() == 0
    assert await env.cog.store.seen_keys(rss_source("Example")) == {"a"}


async def test_rss_fetch_error_is_recorded(db) -> None:
    env = build(db)
    env.bot.web.get.side_effect = TimeoutError()
    assert await env.cog.check_rss() == 0
    assert env.cog.status[rss_source("Example")].error == "TimeoutError"

    env.bot.web.get.side_effect = None
    env.bot.web.get.return_value = response(b"", status=503)
    await env.cog.check_rss()
    assert env.cog.status[rss_source("Example")].error == "HTTP 503"


async def test_rss_check_needs_news_channel(db) -> None:
    env = build(db, channels=False)
    assert await env.cog.check_rss() == 0
    env.bot.web.get.assert_not_awaited()


async def test_forget_old_keeps_keys_still_in_feed(db) -> None:
    store = FeedStore(db)
    old = NOW - SEEN_RETENTION - timedelta(days=1)
    await store.mark_seen("rss:x", ["in-feed", "gone"], old)
    await store.mark_seen("rss:x", ["recent"], NOW)
    assert await store.forget_old("rss:x", ["in-feed"], NOW) == 1
    assert await store.seen_keys("rss:x") == {"in-feed", "recent"}


# --- KEV checks --------------------------------------------------------------------------


async def test_first_kev_check_only_remembers_catalog(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(fixture("kev.json"))
    assert await env.cog.check_kev() == 0
    env.alerts.send.assert_not_awaited()
    assert len(await env.cog.store.seen_keys(KEV_SOURCE) or ()) == 3


async def test_new_kev_entries_are_posted_and_dmed(db) -> None:
    env = build(db)
    subscriber = add_member(env, 1)
    other = add_member(env, 2)
    await env.cog.store.subscribe(1, "fortinet", limit=10)
    await env.cog.store.subscribe(2, "cisco", limit=10)
    env.bot.web.get.return_value = response(kev(kev_item("CVE-2026-0001")))
    await env.cog.check_kev()

    env.bot.web.get.return_value = response(
        kev(kev_item("CVE-2026-0002", "Fortinet", "FortiOS"), kev_item("CVE-2026-0001"))
    )
    assert await env.cog.check_kev() == 1

    env.alerts.send.assert_awaited_once()
    assert env.alerts.send.await_args.kwargs["embed"].title.startswith("CVE-2026-0002")
    subscriber.send.assert_awaited_once()
    assert len(subscriber.send.await_args.kwargs["embeds"]) == 1
    other.send.assert_not_awaited()


async def test_kev_dm_failure_does_not_stop_others(db) -> None:
    env = build(db)
    blocked = add_member(env, 1)
    blocked.send.side_effect = discord.Forbidden(MagicMock(status=403), "DMs closed")
    reachable = add_member(env, 2)
    for user_id in (1, 2):
        await env.cog.store.subscribe(user_id, "acme", limit=10)
    entries = parse_kev(json.loads(kev(kev_item("CVE-2026-0003"))))
    assert await env.cog.notify_subscribers(entries) == 1
    reachable.send.assert_awaited_once()


async def test_kev_without_alert_channel_still_dms(db) -> None:
    env = build(db, channels=False)
    subscriber = add_member(env, 1)
    await env.cog.store.subscribe(1, "acme", limit=10)
    env.bot.web.get.return_value = response(kev(kev_item("CVE-2026-0001", "Other")))
    await env.cog.check_kev()
    env.bot.web.get.return_value = response(
        kev(kev_item("CVE-2026-0002"), kev_item("CVE-2026-0001", "Other"))
    )
    assert await env.cog.check_kev() == 1
    subscriber.send.assert_awaited_once()


# --- subscriptions -----------------------------------------------------------------------


async def test_subscription_limit_and_duplicates(db) -> None:
    store = FeedStore(db)
    assert await store.subscribe(1, "linux", limit=2) is True
    assert await store.subscribe(1, "linux", limit=2) is False
    assert await store.subscribe(1, "cisco", limit=2) is True
    with pytest.raises(ValueError, match="at most 2"):
        await store.subscribe(1, "apple", limit=2)
    assert await store.subscriptions(1) == [(1, "cisco"), (1, "linux")]
    assert await store.unsubscribe(1, "linux") is True
    assert await store.unsubscribe(1, "linux") is False


async def test_subscribe_command_rejects_bad_keyword(db) -> None:
    env = build(db)
    with pytest.raises(UserFacingError):
        await Feeds.subscribe.callback(env.cog, interaction(), "!")


# --- /cve --------------------------------------------------------------------------------


async def test_cve_lookup_is_cached(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(fixture("nvd_cve.json"))
    first = interaction()
    await Feeds.cve.callback(env.cog, first, "cve-2021-44228")

    first.response.defer.assert_awaited_once()
    assert first.followup.send.await_args.kwargs["embed"].title == "CVE-2021-44228"
    call = env.bot.web.get.await_args
    assert call.args[0] == NVD_API_URL
    assert call.kwargs["params"] == {"cveId": "CVE-2021-44228"}
    assert call.kwargs["headers"] == {}

    second = interaction()
    await Feeds.cve.callback(env.cog, second, "CVE-2021-44228")
    assert env.bot.web.get.await_count == 1
    assert second.followup.send.await_args.kwargs["embed"].title == "CVE-2021-44228"


async def test_cve_cache_expires(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(fixture("nvd_cve.json"))
    await Feeds.cve.callback(env.cog, interaction(), "CVE-2021-44228")
    env.clock.now = NOW + timedelta(hours=25)
    await Feeds.cve.callback(env.cog, interaction(), "CVE-2021-44228")
    assert env.bot.web.get.await_count == 2


async def test_cve_invalid_id_makes_no_request(db) -> None:
    env = build(db)
    with pytest.raises(UserFacingError, match="CVE-YYYY-NNNN"):
        await Feeds.cve.callback(env.cog, interaction(), "log4shell")
    env.bot.web.get.assert_not_awaited()


async def test_cve_not_found(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(fixture("nvd_empty.json"))
    with pytest.raises(UserFacingError, match="not in the NVD"):
        await Feeds.cve.callback(env.cog, interaction(), "CVE-2026-99999")


async def test_cve_nvd_error(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(b"", status=403)
    with pytest.raises(UserFacingError, match="HTTP 403"):
        await Feeds.cve.callback(env.cog, interaction(), "CVE-2021-44228")


async def test_nvd_rate_limit_without_key(db) -> None:
    env = build(db)
    env.bot.web.get.return_value = response(fixture("nvd_empty.json"))
    for number in range(5):
        with pytest.raises(UserFacingError, match="not in the NVD"):
            await env.cog.lookup_cve(f"CVE-2026-{1000 + number}")
    with pytest.raises(UserFacingError, match="Too many CVE lookups"):
        await env.cog.lookup_cve("CVE-2026-2000")
    assert env.bot.web.get.await_count == 5


async def test_nvd_api_key_raises_limit_and_is_sent(db) -> None:
    env = build(db, api_key="secret-key")
    assert env.cog.nvd_limit.rate == 50
    env.bot.web.get.return_value = response(fixture("nvd_cve.json"))
    await env.cog.lookup_cve("CVE-2021-44228")
    assert env.bot.web.get.await_args.kwargs["headers"] == {"apiKey": "secret-key"}


def test_kev_entry_search_text_covers_vendor_and_product() -> None:
    item = KevEntry(
        cve_id="CVE-2026-0001",
        vendor="Ivanti",
        product="Connect Secure",
        name="Ivanti Connect Secure bug",
        description="",
        required_action="",
        date_added="",
        due_date="",
        ransomware="",
    )
    assert keyword_matches("connect secure", item.search_text())


def test_clean_text_is_fast_on_hostile_input() -> None:
    started = time.perf_counter()
    assert clean_text("<" * 500_000 + "<b>x</b>", 10)
    assert time.perf_counter() - started < 1
