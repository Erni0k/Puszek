"""Per-user rate limiting for slash commands and component interactions."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Hashable
from typing import TYPE_CHECKING, Any, TypeVar

import discord
from discord import app_commands

from bot.core.errors import CooldownActiveError, ModuleDisabledError, handle_interaction_error
from bot.core.modules import module_of

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

T = TypeVar("T")
Clock = Callable[[], float]


class CooldownBucket:
    """Sliding window limiter: at most ``rate`` hits per ``per`` seconds per key."""

    def __init__(self, rate: int, per: float, clock: Clock = time.monotonic) -> None:
        if rate < 1 or per <= 0:
            raise ValueError("rate must be >= 1 and per > 0")
        self.rate = rate
        self.per = per
        self._clock = clock
        self._hits: dict[Hashable, deque[float]] = {}

    def _prune(self, hits: deque[float], now: float) -> None:
        while hits and now - hits[0] >= self.per:
            hits.popleft()

    def hit(self, key: Hashable) -> float:
        """Record a use. Returns 0 if allowed, else seconds until the next use is allowed.

        A rejected use is not recorded, so retrying does not extend the cooldown.
        """
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        self._prune(hits, now)
        if len(hits) >= self.rate:
            return self.per - (now - hits[0])
        hits.append(now)
        if len(self._hits) > 10_000:
            self.cleanup()
        return 0.0

    def reset(self, key: Hashable) -> None:
        self._hits.pop(key, None)

    def cleanup(self) -> None:
        """Drop keys whose window has fully expired."""
        now = self._clock()
        for key in list(self._hits):
            hits = self._hits[key]
            self._prune(hits, now)
            if not hits:
                del self._hits[key]

    def __len__(self) -> int:
        return len(self._hits)


# Discord sends an autocomplete request at most every few keystrokes, so typing stays far
# below this.
AUTOCOMPLETE_RATE, AUTOCOMPLETE_PER_SECONDS = 20, 10


class Cooldowns:
    """The bot-wide buckets: slash commands, components with forms, and autocomplete."""

    def __init__(self, bot: PuszekBot, clock: Clock = time.monotonic) -> None:
        cfg = bot.config.cooldowns
        self.commands = CooldownBucket(cfg.command_rate, cfg.command_per_seconds, clock)
        self.buttons = CooldownBucket(cfg.button_rate, cfg.button_per_seconds, clock)
        self.autocomplete = CooldownBucket(AUTOCOMPLETE_RATE, AUTOCOMPLETE_PER_SECONDS, clock)


def user_cooldown(rate: int, per: float) -> Callable[[T], T]:
    """App command check: an extra per-user limit for one command.

    Applies on top of the global per-user limit for all commands.
    """
    bucket = CooldownBucket(rate, per)

    async def predicate(interaction: discord.Interaction[Any]) -> bool:
        retry_after = bucket.hit(interaction.user.id)
        if retry_after:
            raise CooldownActiveError(retry_after)
        return True

    return app_commands.check(predicate)


def check_component(source: object, interaction: discord.Interaction[Any]) -> bool:
    """Checks shared by views and forms: home guild, module state and the button limit."""
    bot: PuszekBot = interaction.client  # type: ignore[assignment]
    if interaction.guild_id != bot.home_guild_id:
        return False
    if not bot.modules.is_enabled_for(source):
        raise ModuleDisabledError(module_of(source))
    retry_after = bot.cooldowns.buttons.hit(interaction.user.id)
    if retry_after:
        raise CooldownActiveError(retry_after)
    return True


class _ViewChecks:
    """The checks and the error handler shared by both kinds of view."""

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        return check_component(self, interaction)

    async def on_error(
        self, interaction: discord.Interaction[Any], error: Exception, item: discord.ui.Item[Any]
    ) -> None:
        await handle_interaction_error(interaction, error)


class CooldownView(_ViewChecks, discord.ui.View):
    """Base view for every module: per-user rate limit and the global error handler.

    Subclasses that override ``interaction_check`` must call ``super()`` first.
    """


class CooldownLayout(_ViewChecks, discord.ui.LayoutView):
    """:class:`CooldownView` for messages built from cards (see ``bot.utils.cards``)."""


class ModuleModal(discord.ui.Modal):
    """Base modal for every module: home guild, module state and rate limit checks
    and the global error handler. Subclasses that override ``interaction_check`` must call
    ``super()`` first."""

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        return check_component(self, interaction)

    async def on_error(self, interaction: discord.Interaction[Any], error: Exception) -> None:
        await handle_interaction_error(interaction, error)
