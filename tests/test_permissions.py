from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import discord
import pytest

from bot.config import BotConfig, RolesConfig
from bot.core.errors import MissingStaffLevelError, UserFacingError
from bot.core.permissions import (
    StaffLevel,
    action_problem,
    can_act_on,
    ensure_can_act_on,
    require_staff,
    reserved_role_ids,
    role_assignment_problem,
    staff_level,
    staff_role_ids,
)

OWNER_ID = 1
BOT_ID = 99


def make_member(member_id: int, top: int, role_ids: tuple[int, ...] = ()) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.top_role = top  # ints compare like role positions
    member.roles = [SimpleNamespace(id=r) for r in role_ids]
    member.guild = SimpleNamespace(owner_id=OWNER_ID)
    return member


@pytest.fixture
def bot_member() -> MagicMock:
    return make_member(BOT_ID, top=50)


def test_moderator_can_act_on_lower_member(bot_member) -> None:
    actor = make_member(10, top=20)
    target = make_member(11, top=5)
    assert can_act_on(actor, target, bot_member)


@pytest.mark.parametrize(
    ("actor_top", "target_top", "bot_top", "allowed"),
    [
        (20, 20, 50, False),  # same role: actor not higher
        (20, 30, 50, False),  # target higher than actor
        (40, 30, 30, False),  # bot not higher than target
        (40, 30, 20, False),  # bot below target
        (40, 30, 31, True),
    ],
)
def test_role_hierarchy(actor_top, target_top, bot_top, allowed) -> None:
    actor = make_member(10, top=actor_top)
    target = make_member(11, top=target_top)
    assert can_act_on(actor, target, make_member(BOT_ID, top=bot_top)) is allowed


def test_cannot_act_on_self(bot_member) -> None:
    actor = make_member(10, top=40)
    assert not can_act_on(actor, actor, bot_member)


def test_cannot_act_on_bot(bot_member) -> None:
    actor = make_member(OWNER_ID, top=100)
    assert not can_act_on(actor, bot_member, bot_member)


def test_cannot_act_on_owner(bot_member) -> None:
    actor = make_member(10, top=40)
    owner = make_member(OWNER_ID, top=1)  # even with a low top role
    assert not can_act_on(actor, owner, bot_member)


def test_owner_bypasses_own_hierarchy_but_not_bots(bot_member) -> None:
    owner = make_member(OWNER_ID, top=1)
    assert can_act_on(owner, make_member(11, top=30), bot_member)
    assert not can_act_on(owner, make_member(11, top=60), bot_member)


def test_non_member_user_only_identity_rules(bot_member) -> None:
    actor = make_member(10, top=20)
    user = MagicMock(spec=discord.User)
    user.id = 12
    assert can_act_on(actor, user, bot_member)
    user.id = actor.id
    assert not can_act_on(actor, user, bot_member)


def test_bot_member_defaults_to_guild_me(bot_member) -> None:
    actor = make_member(10, top=20)
    actor.guild = SimpleNamespace(owner_id=OWNER_ID, me=bot_member)
    assert can_act_on(actor, make_member(11, top=5))


def test_ensure_can_act_on_raises_with_reason(bot_member) -> None:
    actor = make_member(10, top=20)
    with pytest.raises(UserFacingError, match="yourself"):
        ensure_can_act_on(actor, actor, bot_member)
    assert action_problem(actor, make_member(11, top=5), bot_member) is None


ROLES = RolesConfig(board=[500], moderators=[600])


@pytest.mark.parametrize(
    ("member_id", "role_ids", "expected"),
    [
        (10, (), StaffLevel.NONE),
        (10, (600,), StaffLevel.MODERATOR),
        (10, (500,), StaffLevel.ADMIN),
        (10, (500, 600), StaffLevel.ADMIN),
        (OWNER_ID, (), StaffLevel.ADMIN),
    ],
)
def test_staff_level(member_id, role_ids, expected) -> None:
    assert staff_level(make_member(member_id, top=1, role_ids=role_ids), ROLES) == expected


def make_interaction(user, guild_id: int = 42) -> MagicMock:
    interaction = MagicMock()
    interaction.client.home_guild_id = 42
    interaction.client.config = BotConfig(roles=ROLES)
    interaction.guild_id = guild_id
    interaction.user = user
    return interaction


async def run_check(level: StaffLevel, interaction) -> bool:
    @require_staff(level)
    async def command(interaction) -> None: ...

    (predicate,) = command.__discord_app_commands_checks__
    return await predicate(interaction)


async def test_require_staff_allows_enough_level() -> None:
    moderator = make_member(10, top=1, role_ids=(600,))
    assert await run_check(StaffLevel.MODERATOR, make_interaction(moderator))


async def test_require_staff_rejects_lower_level() -> None:
    moderator = make_member(10, top=1, role_ids=(600,))
    with pytest.raises(MissingStaffLevelError):
        await run_check(StaffLevel.ADMIN, make_interaction(moderator))


async def test_require_staff_rejects_other_guild_and_dm() -> None:
    admin = make_member(10, top=1, role_ids=(500,))
    with pytest.raises(MissingStaffLevelError):
        await run_check(StaffLevel.MODERATOR, make_interaction(admin, guild_id=7))
    with pytest.raises(MissingStaffLevelError):
        await run_check(StaffLevel.MODERATOR, make_interaction(MagicMock(spec=discord.User)))


def make_role(position: int, *, perms: discord.Permissions | None = None, **kwargs) -> MagicMock:
    role = MagicMock()
    role.permissions = perms or discord.Permissions(send_messages=True)
    role.managed = kwargs.get("managed", False)
    role.is_default.return_value = kwargs.get("default", False)
    role.__ge__ = lambda self, other: position >= other
    return role


def test_role_assignment_rules(bot_member) -> None:
    actor = make_member(10, top=20)
    assert role_assignment_problem(make_role(10), actor, bot_member, set()) is None
    assert role_assignment_problem(make_role(20), actor, bot_member, set())  # not below actor
    assert role_assignment_problem(make_role(10, managed=True), actor, bot_member, set())
    assert role_assignment_problem(make_role(10, default=True), actor, bot_member, set())
    admin_perms = discord.Permissions(administrator=True)
    assert role_assignment_problem(make_role(10, perms=admin_perms), actor, bot_member, set())
    owner = make_member(OWNER_ID, top=1)
    assert role_assignment_problem(make_role(30), owner, bot_member, set()) is None
    assert role_assignment_problem(make_role(50), owner, bot_member, set())  # not below the bot


def test_staff_roles_are_reserved() -> None:
    roles = RolesConfig(board=[200000000000000001], moderators=[200000000000000002])
    assert staff_role_ids(roles) == {200000000000000001, 200000000000000002}
    bot = SimpleNamespace(
        config=SimpleNamespace(roles=roles),
        settings_store=SimpleNamespace(get={"roles.member": 3, "roles.newcomer": None}.get),
    )
    assert reserved_role_ids(bot) == {200000000000000001, 200000000000000002, 3}  # type: ignore[arg-type]
