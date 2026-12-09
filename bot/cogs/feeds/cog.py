"""Security news from RSS feeds, CISA KEV alerts with keyword DMs, and NVD CVE lookups."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from yarl import URL

from bot.cogs.feeds.formatting import cve_embed, kev_embed, news_embed
from bot.cogs.feeds.parsing import (
    CveDetails,
    FeedEntry,
    KevEntry,
    match_subscriptions,
    normalize_cve_id,
    normalize_keyword,
    parse_feed,
    parse_kev,
    parse_nvd,
    select_new,
)
from bot.cogs.feeds.store import FeedStore
from bot.core.cooldowns import CooldownBucket, user_cooldown
from bot.core.errors import UserFacingError, report_error
from bot.core.http import HttpError, is_host_allowed
from bot.core.permissions import StaffLevel, require_staff
from bot.utils.embeds import Trusted, bullet_list, escape_user_text, info_embed, success_embed
from bot.utils.time import discord_timestamp

if TYPE_CHECKING:
    from bot.config import FeedsConfig
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

NVD_API_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
# NVD limits per IP: 5 requests per 30 s without an API key, 50 with one.
NVD_WINDOW_SECONDS = 30
NVD_RATE = 5
NVD_RATE_WITH_KEY = 50
FEED_MAX_BYTES = 2_000_000
NVD_MAX_BYTES = 3_000_000
KEV_SOURCE = "kev"
MAX_DM_EMBEDS = 10
NO_MENTIONS = discord.AllowedMentions.none()

Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def rss_source(name: str) -> str:
    return f"rss:{name.casefold()}"[:80]


@dataclass(slots=True)
class CheckStatus:
    """Outcome of the last check of one source, shown by ``/feeds status``."""

    checked_at: datetime
    error: str | None = None
    posted: int = 0


class FetchError(Exception):
    """A source could not be fetched or parsed. The message names only the error type."""


class Feeds(commands.Cog):
    cve_alerts = app_commands.Group(
        name="cve-alerts",
        description="DMs about new known exploited vulnerabilities",
        guild_only=True,
    )
    feeds = app_commands.Group(
        name="feeds",
        description="News feeds",
        guild_only=True,
        default_permissions=discord.Permissions(manage_messages=True),
    )

    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock
        self.store = FeedStore(bot.db)
        rate = NVD_RATE_WITH_KEY if bot.settings.nvd_api_key else NVD_RATE
        self.nvd_limit = CooldownBucket(rate, NVD_WINDOW_SECONDS)
        self.status: dict[str, CheckStatus] = {}
        self._rss_lock = asyncio.Lock()
        self._kev_lock = asyncio.Lock()

    @property
    def options(self) -> FeedsConfig:
        return self.bot.config.feeds

    def disallowed_urls(self) -> list[str]:
        """Configured URLs whose host is not in ``http.allowed_domains``."""
        urls = [source.url for source in self.options.rss]
        if self.options.kev_url:
            urls.append(self.options.kev_url)
        urls.append(NVD_API_URL)
        allowed = self.bot.config.http.allowed_domains
        return [url for url in urls if not is_host_allowed(URL(url).host or "", allowed)]

    async def cog_load(self) -> None:
        for url in self.disallowed_urls():
            log.warning("Feed URL host is not in http.allowed_domains: %s", URL(url).host)
        self.rss_task.change_interval(minutes=self.options.rss_interval_minutes)
        self.kev_task.change_interval(hours=self.options.kev_interval_hours)
        self.rss_task.start()
        self.kev_task.start()

    async def cog_unload(self) -> None:
        self.rss_task.cancel()
        self.kev_task.cancel()

    def channel(self, key: str) -> discord.TextChannel | discord.Thread | None:
        channel_id = self.bot.settings_store.get(key)
        if channel_id is None:
            return None
        channel = self.bot.get_channel(channel_id)
        return channel if isinstance(channel, discord.TextChannel | discord.Thread) else None

    # --- fetching ----------------------------------------------------------------------

    async def fetch(self, url: str, max_bytes: int, **kwargs: Any) -> bytes:
        try:
            response = await self.bot.web.get(url, max_bytes=max_bytes, **kwargs)
        except (HttpError, TimeoutError, aiohttp.ClientError) as exc:
            raise FetchError(type(exc).__name__) from exc
        if not response.ok:
            raise FetchError(f"HTTP {response.status}")
        return response.body

    async def fetch_feed(self, url: str) -> list[FeedEntry]:
        body = await self.fetch(url, FEED_MAX_BYTES)
        try:
            return parse_feed(body)
        except ValueError as exc:
            raise FetchError("invalid feed") from exc

    async def fetch_kev(self, url: str) -> list[KevEntry]:
        body = await self.fetch(url, self.bot.config.http.max_response_bytes)
        try:
            return parse_kev(json.loads(body))
        except ValueError as exc:
            raise FetchError("invalid KEV catalog") from exc

    # --- RSS ---------------------------------------------------------------------------

    @tasks.loop(minutes=30)
    async def rss_task(self) -> None:
        if not self.bot.modules.is_enabled_for(self):
            return
        try:
            await self.check_rss()
        except Exception as exc:
            await report_error(self.bot, exc, "feeds RSS task")

    @rss_task.before_loop
    async def before_rss_task(self) -> None:
        await self.bot.wait_until_ready()

    async def check_rss(self) -> int:
        """Check every feed once. Returns the number of posted entries."""
        channel = self.channel("channels.news")
        if channel is None:
            return 0
        posted = 0
        async with self._rss_lock:
            for source in self.options.rss:
                status = CheckStatus(checked_at=self.clock())
                self.status[rss_source(source.name)] = status
                try:
                    entries = await self.fetch_feed(source.url)
                except FetchError as exc:
                    status.error = str(exc)
                    log.info("Could not check feed %s: %s", source.name, exc)
                    continue
                status.posted = await self.handle_feed(source.name, entries, channel)
                posted += status.posted
        return posted

    async def handle_feed(
        self, name: str, entries: list[FeedEntry], channel: discord.abc.Messageable
    ) -> int:
        """Post the new entries of one feed and remember them. On the first check of a
        feed its current entries are only remembered, so the channel is not flooded."""
        source = rss_source(name)
        now = self.clock()
        seen = await self.store.seen_keys(source)
        if seen is None:
            await self.store.mark_seen(source, (e.key for e in entries), now)
            return 0
        posted = 0
        for entry in select_new(entries, seen, self.options.max_entries_per_feed):
            try:
                await channel.send(embed=news_embed(name, entry), allowed_mentions=NO_MENTIONS)
            except discord.HTTPException as exc:
                log.warning("Could not post a news entry: HTTP %s", exc.status)
                break
            await self.store.mark_seen(source, [entry.key], now)
            posted += 1
        await self.store.forget_old(source, (e.key for e in entries), now)
        return posted

    # --- CISA KEV ----------------------------------------------------------------------

    @tasks.loop(hours=6)
    async def kev_task(self) -> None:
        if not self.bot.modules.is_enabled_for(self) or not self.options.kev_url:
            return
        try:
            await self.check_kev()
        except Exception as exc:
            await report_error(self.bot, exc, "feeds KEV task")

    @kev_task.before_loop
    async def before_kev_task(self) -> None:
        await self.bot.wait_until_ready()

    async def check_kev(self) -> int:
        """Fetch the KEV catalog, post new entries and DM matching subscribers. Returns
        the number of new entries handled."""
        url = self.options.kev_url
        if not url:
            return 0
        async with self._kev_lock:
            status = CheckStatus(checked_at=self.clock())
            self.status[KEV_SOURCE] = status
            try:
                entries = await self.fetch_kev(url)
            except FetchError as exc:
                status.error = str(exc)
                log.info("Could not check the KEV catalog: %s", exc)
                return 0
            new = await self.handle_kev(entries)
            status.posted = len(new)
        await self.notify_subscribers(new)
        return len(new)

    async def handle_kev(self, entries: list[KevEntry]) -> list[KevEntry]:
        """Post new KEV entries to ``channels.cve_alerts`` (if set) and remember them.
        On the first check the whole catalog is only remembered."""
        now = self.clock()
        seen = await self.store.seen_keys(KEV_SOURCE)
        if seen is None:
            await self.store.mark_seen(KEV_SOURCE, (e.key for e in entries), now)
            return []
        channel = self.channel("channels.cve_alerts")
        handled = []
        for entry in select_new(entries, seen, self.options.max_kev_per_check):
            if channel is not None:
                try:
                    await channel.send(embed=kev_embed(entry), allowed_mentions=NO_MENTIONS)
                except discord.HTTPException as exc:
                    log.warning("Could not post a KEV entry: HTTP %s", exc.status)
                    break
            await self.store.mark_seen(KEV_SOURCE, [entry.key], now)
            handled.append(entry)
        return handled

    async def notify_subscribers(self, entries: list[KevEntry]) -> int:
        """DM members whose keywords match ``entries``. Returns the number of DMs sent."""
        if not entries:
            return 0
        guild = self.bot.get_guild(self.bot.home_guild_id)
        if guild is None:
            return 0
        matches = match_subscriptions(entries, await self.store.subscriptions())
        sent = 0
        for user_id, matched in matches.items():
            member = guild.get_member(user_id)
            if member is None:
                continue
            try:
                await member.send(
                    content="New known exploited vulnerabilities match your keywords "
                    "(change them with `/cve-alerts`):",
                    embeds=[kev_embed(entry) for entry in matched[:MAX_DM_EMBEDS]],
                    allowed_mentions=NO_MENTIONS,
                )
            except discord.HTTPException as exc:
                log.info("Could not DM a KEV subscriber: HTTP %s", exc.status)
                continue
            sent += 1
        return sent

    # --- /cve --------------------------------------------------------------------------

    async def lookup_cve(self, interaction: discord.Interaction[Any], cve_id: str) -> CveDetails:
        """The CVE from the cache or the NVD. Defers ``interaction`` before a request."""
        max_age = timedelta(hours=self.options.cve_cache_hours)
        cached = await self.store.cached_cve(cve_id, max_age, self.clock())
        if cached is not None:
            return cached
        retry_after = self.nvd_limit.hit("nvd")
        if retry_after:
            raise UserFacingError(
                f"Too many CVE lookups right now. Try again in {math.ceil(retry_after)} s."
            )
        await interaction.response.defer(thinking=True)
        headers = {}
        if self.bot.settings.nvd_api_key is not None:
            headers["apiKey"] = self.bot.settings.nvd_api_key.get_secret_value()
        try:
            body = await self.fetch(
                NVD_API_URL, NVD_MAX_BYTES, params={"cveId": cve_id}, headers=headers
            )
            details = parse_nvd(json.loads(body))
        except FetchError as exc:
            log.info("NVD lookup failed: %s", exc)
            raise UserFacingError(f"The NVD did not answer ({exc}). Try again later.") from exc
        except ValueError as exc:
            raise UserFacingError("The NVD sent an invalid answer. Try again later.") from exc
        if details is None or details.cve_id != cve_id:
            raise UserFacingError(f"{cve_id} is not in the NVD (yet).")
        now = self.clock()
        await self.store.cache_cve(details, now)
        await self.store.prune_cve_cache(max_age, now)
        return details

    @app_commands.command(name="cve", description="Look up a CVE in the NVD")
    @app_commands.describe(cve_id="For example CVE-2021-44228")
    @app_commands.rename(cve_id="id")
    @app_commands.guild_only()
    @user_cooldown(3, 30)
    async def cve(
        self, interaction: discord.Interaction, cve_id: app_commands.Range[str, 1, 32]
    ) -> None:
        try:
            normalized = normalize_cve_id(cve_id)
        except ValueError as exc:
            raise UserFacingError(str(exc)) from None
        details = await self.lookup_cve(interaction, normalized)
        embed = cve_embed(details)
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, allowed_mentions=NO_MENTIONS)
        else:
            await interaction.response.send_message(embed=embed, allowed_mentions=NO_MENTIONS)

    # --- /cve-alerts -------------------------------------------------------------------

    @cve_alerts.command(name="subscribe", description="Get a DM when a new KEV entry matches")
    @app_commands.describe(keyword="Vendor, product or word, e.g. fortinet, exchange, ios")
    async def subscribe(
        self, interaction: discord.Interaction, keyword: app_commands.Range[str, 1, 50]
    ) -> None:
        try:
            word = normalize_keyword(keyword)
            added = await self.store.subscribe(
                interaction.user.id, word, self.options.max_subscriptions_per_user
            )
        except ValueError as exc:
            raise UserFacingError(str(exc)) from None
        shown = escape_user_text(word)
        text = (
            f"You will get a DM when a new known exploited vulnerability matches **{shown}**. "
            "Keep DMs from server members on."
            if added
            else f"You are already subscribed to **{shown}**."
        )
        await interaction.response.send_message(
            embed=success_embed("CVE alerts", Trusted(text)), ephemeral=True
        )

    async def keyword_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        current = current.casefold()
        return [
            app_commands.Choice(name=keyword, value=keyword)
            for _, keyword in await self.store.subscriptions(interaction.user.id)
            if current in keyword
        ][:25]

    @cve_alerts.command(name="unsubscribe", description="Stop DMs for a keyword")
    @app_commands.autocomplete(keyword=keyword_autocomplete)
    async def unsubscribe(
        self, interaction: discord.Interaction, keyword: app_commands.Range[str, 1, 50]
    ) -> None:
        try:
            word = normalize_keyword(keyword)
        except ValueError as exc:
            raise UserFacingError(str(exc)) from None
        if not await self.store.unsubscribe(interaction.user.id, word):
            raise UserFacingError("You are not subscribed to that keyword.")
        text = Trusted(f"Unsubscribed from **{escape_user_text(word)}**.")
        await interaction.response.send_message(
            embed=success_embed("CVE alerts", text), ephemeral=True
        )

    @cve_alerts.command(name="list", description="Show your keywords")
    async def list_subscriptions(self, interaction: discord.Interaction) -> None:
        keywords = [k for _, k in await self.store.subscriptions(interaction.user.id)]
        description = bullet_list(keywords) if keywords else "You have no keywords."
        await interaction.response.send_message(
            embed=info_embed("Your CVE alert keywords", description), ephemeral=True
        )

    # --- /feeds status -----------------------------------------------------------------

    def status_line(self, label: str, key: str) -> str:
        status = self.status.get(key)
        if status is None:
            return f"{label}: not checked yet"
        when = discord_timestamp(status.checked_at, "R")
        if status.error:
            return f"{label}: failed {when} ({status.error})"
        return f"{label}: checked {when}, {status.posted} new"

    @feeds.command(name="status", description="Show the feed sources and their last check")
    @require_staff(StaffLevel.MODERATOR)
    async def feeds_status(self, interaction: discord.Interaction) -> None:
        news = self.bot.settings_store.get("channels.news")
        alerts = self.bot.settings_store.get("channels.cve_alerts")
        lines = [
            f"News channel: {f'<#{news}>' if news else 'not set (`channels.news`)'}",
            f"CVE alerts: {f'<#{alerts}>' if alerts else 'not set (`channels.cve_alerts`)'}",
            "",
        ]
        lines += [
            self.status_line(escape_user_text(source.name), rss_source(source.name))
            for source in self.options.rss
        ] or ["No RSS feeds in `feeds.rss`."]
        if self.options.kev_url:
            lines.append(self.status_line("CISA KEV", KEV_SOURCE))
        blocked = sorted({URL(url).host or "" for url in self.disallowed_urls()})
        if blocked:
            hosts = ", ".join(f"`{host}`" for host in blocked)
            lines += ["", f"⚠️ Not in `http.allowed_domains`: {hosts}"]
        await interaction.response.send_message(
            embed=info_embed("Feeds", Trusted("\n".join(lines))), ephemeral=True
        )
