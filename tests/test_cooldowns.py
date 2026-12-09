from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from bot.core.cooldowns import CooldownBucket, CooldownView, ModuleModal, user_cooldown
from bot.core.errors import CooldownActiveError, ModuleDisabledError, UserFacingError
from bot.core.tree import PuszekTree


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def test_bucket_allows_rate_then_blocks(clock) -> None:
    bucket = CooldownBucket(rate=2, per=10, clock=clock)
    assert bucket.hit(1) == 0
    assert bucket.hit(1) == 0
    assert bucket.hit(1) == pytest.approx(10)
    clock.now += 4
    assert bucket.hit(1) == pytest.approx(6)


def test_bucket_is_per_user(clock) -> None:
    bucket = CooldownBucket(rate=1, per=10, clock=clock)
    assert bucket.hit(1) == 0
    assert bucket.hit(2) == 0
    assert bucket.hit(1) > 0


def test_bucket_window_slides(clock) -> None:
    bucket = CooldownBucket(rate=2, per=10, clock=clock)
    bucket.hit(1)
    clock.now += 6
    bucket.hit(1)
    clock.now += 5  # first hit expired, second still counts
    assert bucket.hit(1) == 0
    assert bucket.hit(1) > 0


def test_rejected_hits_do_not_extend_cooldown(clock) -> None:
    bucket = CooldownBucket(rate=1, per=10, clock=clock)
    bucket.hit(1)
    for _ in range(5):
        clock.now += 1
        bucket.hit(1)
    clock.now += 5
    assert bucket.hit(1) == 0


def test_bucket_cleanup_and_reset(clock) -> None:
    bucket = CooldownBucket(rate=1, per=10, clock=clock)
    bucket.hit(1)
    bucket.hit(2)
    bucket.reset(1)
    assert bucket.hit(1) == 0
    clock.now += 11
    bucket.cleanup()
    assert len(bucket) == 0


@pytest.mark.parametrize(("rate", "per"), [(0, 1), (1, 0)])
def test_bucket_rejects_bad_config(rate, per) -> None:
    with pytest.raises(ValueError):
        CooldownBucket(rate, per)


async def test_user_cooldown_check() -> None:
    @user_cooldown(1, 60)
    async def command(interaction) -> None: ...

    (predicate,) = command.__discord_app_commands_checks__
    interaction = SimpleNamespace(user=SimpleNamespace(id=5))
    assert await predicate(interaction)
    with pytest.raises(CooldownActiveError):
        await predicate(interaction)
    assert await predicate(SimpleNamespace(user=SimpleNamespace(id=6)))


def make_bot(clock, *, enabled: bool = True) -> MagicMock:
    bot = MagicMock()
    bot.home_guild_id = 42
    bot.cooldowns.commands = CooldownBucket(2, 10, clock)
    bot.cooldowns.buttons = CooldownBucket(1, 5, clock)
    bot.modules.is_enabled_for.return_value = enabled
    return bot


def make_interaction(bot, *, type_=discord.InteractionType.application_command, guild_id=42):
    interaction = MagicMock()
    interaction.client = bot
    interaction.guild_id = guild_id
    interaction.user.id = 7
    interaction.type = type_
    interaction.command = None
    return interaction


def make_tree(bot) -> PuszekTree:
    tree = PuszekTree.__new__(PuszekTree)
    tree.client = bot
    return tree


async def test_tree_applies_global_command_cooldown(clock) -> None:
    bot = make_bot(clock)
    tree = make_tree(bot)
    interaction = make_interaction(bot)
    assert await tree.interaction_check(interaction)
    assert await tree.interaction_check(interaction)
    with pytest.raises(CooldownActiveError):
        await tree.interaction_check(interaction)


async def test_tree_autocomplete_not_rate_limited(clock) -> None:
    bot = make_bot(clock)
    tree = make_tree(bot)
    interaction = make_interaction(bot, type_=discord.InteractionType.autocomplete)
    for _ in range(10):
        assert await tree.interaction_check(interaction)


async def test_tree_rejects_other_guild(clock) -> None:
    bot = make_bot(clock)
    with pytest.raises(UserFacingError):
        await make_tree(bot).interaction_check(make_interaction(bot, guild_id=7))


async def test_tree_blocks_disabled_module(clock) -> None:
    bot = make_bot(clock, enabled=False)
    interaction = make_interaction(bot)
    interaction.command = SimpleNamespace(binding=object())
    with pytest.raises(ModuleDisabledError):
        await make_tree(bot).interaction_check(interaction)


async def test_view_applies_button_cooldown(clock) -> None:
    bot = make_bot(clock)
    view = CooldownView()
    interaction = make_interaction(bot, type_=discord.InteractionType.component)
    assert await view.interaction_check(interaction)
    with pytest.raises(CooldownActiveError):
        await view.interaction_check(interaction)
    clock.now += 5
    assert await view.interaction_check(interaction)


async def test_view_blocks_disabled_module_and_other_guild(clock) -> None:
    bot = make_bot(clock, enabled=False)
    view = CooldownView()
    with pytest.raises(ModuleDisabledError):
        await view.interaction_check(make_interaction(bot))
    other = make_interaction(make_bot(clock), guild_id=7)
    assert await view.interaction_check(other) is False


async def test_modal_blocks_disabled_module_and_other_guild(clock) -> None:
    modal = ModuleModal(title="Test")
    assert await modal.interaction_check(make_interaction(make_bot(clock))) is True
    with pytest.raises(ModuleDisabledError):
        await modal.interaction_check(make_interaction(make_bot(clock, enabled=False)))
    other = make_interaction(make_bot(clock), guild_id=7)
    assert await modal.interaction_check(other) is False


async def test_view_errors_go_to_handler(clock) -> None:
    bot = make_bot(clock)
    interaction = make_interaction(bot, type_=discord.InteractionType.component)
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()
    await CooldownView().on_error(interaction, CooldownActiveError(3), MagicMock())
    message = interaction.response.send_message.await_args
    assert "too fast" in message.args[0]
    assert message.kwargs["ephemeral"] is True
