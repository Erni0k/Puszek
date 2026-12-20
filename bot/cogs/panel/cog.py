"""Starts and stops the panel's HTTP server with the cog, and deletes expired sessions."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING

from aiohttp import web
from discord.ext import commands, tasks

from bot.cogs.panel.oauth import TOKEN_URL
from bot.cogs.panel.server import create_app
from bot.cogs.panel.sessions import delete_expired_sessions
from bot.core.errors import report_error
from bot.core.http import DisallowedURLError

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)


class Panel(commands.Cog):
    def __init__(self, bot: PuszekBot) -> None:
        self.bot = bot
        self.runner: web.AppRunner | None = None

    def start_problem(self) -> str | None:
        """Why the server cannot start, or ``None``."""
        if self.bot.settings.panel_client_secret is None:
            return "PANEL_CLIENT_SECRET is not set"
        try:
            self.bot.web.check_url(TOKEN_URL)
        except DisallowedURLError:
            return "discord.com is not in http.allowed_domains"
        return None

    async def cog_load(self) -> None:
        config = self.bot.config.panel
        if not config.enabled:
            return
        problem = self.start_problem()
        if problem is not None:
            log.error("Web panel not started: %s", problem)
            return
        # No access log: the login callback URL carries the authorization code.
        runner = web.AppRunner(create_app(self.bot), access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, config.host, config.port).start()
        except OSError as error:
            # The rest of the bot keeps working without the panel.
            await runner.cleanup()
            log.error("Web panel not started: port %s: %s", config.port, error.strerror)
            return
        self.runner = runner
        self.purge_sessions.start()
        log.info("Web panel listening on %s:%s", config.host, config.port)

    async def cog_unload(self) -> None:
        self.purge_sessions.cancel()
        if (task := self.purge_sessions.get_task()) is not None:
            # Let a running cleanup close its database connection first.
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    @tasks.loop(hours=1)
    async def purge_sessions(self) -> None:
        """Expired sessions are refused anyway; this keeps the table small."""
        try:
            await delete_expired_sessions(self.bot.db)
        except Exception as error:
            await report_error(self.bot, error, "panel session cleanup")
