from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import discord

from bot.config import BotConfig
from bot.tools.bootstrap import (
    LOG_CATEGORY,
    LOG_CHANNELS,
    ROLES,
    Action,
    GuildLayout,
    Step,
    apply_steps,
    config_snippet,
    plan_bootstrap,
)


def by_key(steps: list[Step]) -> dict[str, Step]:
    return {step.config_key: step for step in steps}


def test_empty_server_creates_everything() -> None:
    steps = plan_bootstrap(BotConfig(), GuildLayout(channels={}, roles={}))
    assert len(steps) == len(LOG_CHANNELS) + len(ROLES)
    assert all(step.action is Action.CREATE for step in steps)
    # Roles come first: the log category needs the staff roles.
    assert [s.kind for s in steps[: len(ROLES)]] == ["roles"] * len(ROLES)


def test_configured_ids_are_kept() -> None:
    config = BotConfig.model_validate(
        {"channels": {"mod_log": 10}, "roles": {"board": [99, 20], "member": 30}}
    )
    layout = GuildLayout(channels={10: "my-mod-log"}, roles={20: "Zarząd", 30: "Członek"})
    steps = by_key(plan_bootstrap(config, layout))
    assert steps["channels.mod_log"] == Step("channels", "mod_log", "my-mod-log", Action.KEEP, 10)
    assert steps["roles.board"].action is Action.KEEP
    assert steps["roles.board"].id == 20
    assert steps["roles.member"].action is Action.KEEP


def test_stale_id_falls_back_to_name_then_create() -> None:
    config = BotConfig.model_validate({"channels": {"mod_log": 10, "alerts": 11}})
    layout = GuildLayout(channels={50: "mod-log"}, roles={60: "Moderators"})
    steps = by_key(plan_bootstrap(config, layout))
    assert steps["channels.mod_log"].action is Action.REUSE
    assert steps["channels.mod_log"].id == 50
    assert steps["channels.alerts"].action is Action.CREATE
    assert steps["roles.moderators"].action is Action.REUSE


def test_config_snippet_lists_only_new_ids() -> None:
    steps = [
        Step("channels", "mod_log", "mod-log", Action.KEEP, 1),
        Step("channels", "alerts", "alerts", Action.CREATE, 2),
        Step("roles", "board", "Board", Action.REUSE, 3),
        Step("roles", "member", "Member", Action.CREATE),  # dry run: no ID yet
    ]
    assert config_snippet(steps) == "channels:\n  alerts: 2\nroles:\n  board: [3]"


def make_guild() -> MagicMock:
    guild = MagicMock(spec=discord.Guild)
    counter = iter(range(1000, 2000))

    async def create(*args, **kwargs):
        return MagicMock(id=next(counter))

    guild.create_role = AsyncMock(side_effect=create)
    guild.create_category = AsyncMock(side_effect=create)
    guild.create_text_channel = AsyncMock(side_effect=create)
    guild.default_role = MagicMock(spec=discord.Role)
    board = MagicMock(spec=discord.Role)
    board.id = 5
    guild.roles = [board]
    return guild


async def test_apply_creates_roles_then_private_category() -> None:
    guild = make_guild()
    bot_member = MagicMock(spec=discord.Member)
    steps = [
        Step("roles", "board", "Board", Action.KEEP, 5),
        Step("roles", "member", "Member", Action.CREATE),
        Step("channels", "mod_log", "mod-log", Action.CREATE),
        Step("channels", "alerts", "alerts", Action.REUSE, 7),
    ]
    done = await apply_steps(guild, bot_member, [], steps, staff_ids={5})

    assert all(step.id for step in done)
    role_kwargs = guild.create_role.await_args.kwargs
    assert role_kwargs["name"] == "Member"
    assert role_kwargs["permissions"] == discord.Permissions.none()
    category_call = guild.create_category.await_args
    assert category_call.args == (LOG_CATEGORY,)
    overwrites = category_call.kwargs["overwrites"]
    assert overwrites[guild.default_role].view_channel is False
    assert overwrites[guild.roles[0]].view_channel is True
    assert overwrites[bot_member].send_messages is True
    guild.create_text_channel.assert_awaited_once()


async def test_apply_without_channels_to_create_makes_no_category() -> None:
    guild = make_guild()
    steps = [Step("channels", "mod_log", "mod-log", Action.KEEP, 1)]
    await apply_steps(guild, MagicMock(spec=discord.Member), [], steps, staff_ids=set())
    guild.create_category.assert_not_awaited()


async def test_new_staff_role_can_see_log_category() -> None:
    guild = make_guild()  # guild.roles stays stale, as without a gateway connection
    steps = [
        Step("roles", "moderators", "Moderators", Action.CREATE),
        Step("channels", "mod_log", "mod-log", Action.CREATE),
    ]
    done = await apply_steps(guild, MagicMock(spec=discord.Member), [], steps, staff_ids=set())
    overwrites = guild.create_category.await_args.kwargs["overwrites"]
    assert done[0].id in {target.id for target in overwrites if isinstance(target, MagicMock)}
