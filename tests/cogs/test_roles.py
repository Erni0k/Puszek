from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import select

from bot.cogs.roles.cog import Roles
from bot.cogs.roles.models import RolePanel, RolePanelEntry
from bot.cogs.roles.panels import (
    RoleButton,
    RoleSelect,
    build_panel_view,
    button_custom_id,
    parse_button_custom_id,
    parse_select_custom_id,
    parse_select_values,
    run_panel_action,
    select_custom_id,
    toggle_plan,
    validate_emoji,
    validate_panel_name,
)
from bot.config import BotConfig
from bot.core.cooldowns import CooldownBucket
from bot.core.errors import UserFacingError
from bot.core.permissions import (
    RESERVED_ROLE_MESSAGE,
    bot_role_problem,
    role_assignment_problem,
)
from bot.db.base import Base, create_engine, create_session_factory

GUILD_ID = 42
OWNER_ID = 1
BOT_ID = 99
MESSAGE_ID = 777
MOD_ROLE = 100000000000000500
BOARD_ROLE = 100000000000000600
MEMBER_ROLE = 100000000000000700
NEWCOMER_ROLE = 100000000000000800
RED = 200000000000000001
BLUE = 200000000000000002
GREEN = 200000000000000003


@dataclass(eq=False)
class FakeRole:
    id: int
    position: int = 10
    permissions: discord.Permissions = field(
        default_factory=lambda: discord.Permissions(send_messages=True)
    )
    managed: bool = False
    default: bool = False
    name: str = "role"

    def is_default(self) -> bool:
        return self.default

    @property
    def mention(self) -> str:
        return f"<@&{self.id}>"

    def _pos(self, other: object) -> int:
        return other.position if isinstance(other, FakeRole) else int(other)  # type: ignore[arg-type]

    def __ge__(self, other: object) -> bool:
        return self.position >= self._pos(other)

    def __lt__(self, other: object) -> bool:
        return self.position < self._pos(other)


def make_member(member_id: int, top: int, roles: list[FakeRole] | None = None) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.top_role = top
    member.roles = list(roles or [])
    member.guild = SimpleNamespace(owner_id=OWNER_ID)
    member.add_roles = AsyncMock()
    member.remove_roles = AsyncMock()
    return member


@pytest.fixture
def bot_member() -> MagicMock:
    member = make_member(BOT_ID, top=50)
    member.guild_permissions = discord.Permissions(manage_roles=True)
    return member


@pytest.fixture
def actor() -> MagicMock:
    return make_member(10, top=40)


# --- custom IDs --------------------------------------------------------------------------


def test_button_custom_id_round_trip() -> None:
    custom_id = button_custom_id(12, RED)
    assert len(custom_id) <= 100
    assert parse_button_custom_id(custom_id) == (12, RED)


def test_select_custom_id_round_trip() -> None:
    assert parse_select_custom_id(select_custom_id(3)) == 3


@pytest.mark.parametrize(
    "custom_id",
    [
        "",
        "puszek:roles:b:1",
        f"puszek:roles:b:x:{RED}",
        "puszek:roles:b:1:123",  # not a snowflake
        f"puszek:roles:b:1:{RED}:extra",
        f"puszek:roles:b:-1:{RED}",
        f"puszek:roles:b:1234567890:{RED}",  # panel ID too long
        f"other:roles:b:1:{RED}",
        f" puszek:roles:b:1:{RED}",
        f"puszek:roles:b:1:{RED}\n",
    ],
)
def test_malformed_button_custom_ids_are_rejected(custom_id: str) -> None:
    assert parse_button_custom_id(custom_id) is None


@pytest.mark.parametrize("custom_id", ["puszek:roles:s:", "puszek:roles:s:1:2", "puszek:roles:s:a"])
def test_malformed_select_custom_ids_are_rejected(custom_id: str) -> None:
    assert parse_select_custom_id(custom_id) is None


def test_select_values_must_be_panel_roles() -> None:
    assert parse_select_values([str(RED), str(BLUE), str(RED)], [RED, BLUE]) == [RED, BLUE]
    with pytest.raises(UserFacingError):
        parse_select_values([str(GREEN)], [RED, BLUE])
    with pytest.raises(UserFacingError):
        parse_select_values(["not-a-role"], [RED])
    with pytest.raises(UserFacingError):
        parse_select_values([f"{RED} "], [RED])


# --- role validation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "perm",
    [
        "administrator",
        "manage_guild",
        "manage_roles",
        "manage_channels",
        "ban_members",
        "kick_members",
        "manage_webhooks",
    ],
)
def test_dangerous_permissions_are_refused(perm: str, actor, bot_member) -> None:
    role = FakeRole(RED, permissions=discord.Permissions(**{perm: True}))
    assert role_assignment_problem(role, actor, bot_member, set())
    assert bot_role_problem(role, bot_member, set())


def test_safe_role_is_accepted(actor, bot_member) -> None:
    assert role_assignment_problem(FakeRole(RED), actor, bot_member, set()) is None
    assert bot_role_problem(FakeRole(RED), bot_member, set()) is None


@pytest.mark.parametrize(
    "role",
    [
        FakeRole(RED, position=50),  # same as the bot
        FakeRole(RED, position=60),  # above the bot
        FakeRole(RED, managed=True),
        FakeRole(GUILD_ID, default=True),
    ],
)
def test_unassignable_roles_are_refused(role, actor, bot_member) -> None:
    assert role_assignment_problem(role, actor, bot_member, set())
    assert bot_role_problem(role, bot_member, set())


def test_role_must_be_below_actor(bot_member) -> None:
    low_actor = make_member(10, top=10)
    assert role_assignment_problem(FakeRole(RED, position=10), low_actor, bot_member, set())
    owner = make_member(OWNER_ID, top=1)
    assert role_assignment_problem(FakeRole(RED, position=10), owner, bot_member, set()) is None


@pytest.mark.parametrize("role_id", [MOD_ROLE, BOARD_ROLE, MEMBER_ROLE, NEWCOMER_ROLE])
def test_reserved_roles_are_refused(role_id: int, actor, bot_member) -> None:
    reserved = {MOD_ROLE, BOARD_ROLE, MEMBER_ROLE, NEWCOMER_ROLE}
    role = FakeRole(role_id)
    assert role_assignment_problem(role, actor, bot_member, reserved) == RESERVED_ROLE_MESSAGE
    assert bot_role_problem(role, bot_member, reserved) == RESERVED_ROLE_MESSAGE


def test_toggle_plan() -> None:
    assert toggle_plan([], [RED], [RED, BLUE], exclusive=False) == ([RED], [])
    assert toggle_plan([RED], [RED], [RED, BLUE], exclusive=False) == ([], [RED])
    assert toggle_plan([RED], [RED, BLUE], [RED, BLUE], exclusive=False) == ([BLUE], [RED])


def test_toggle_plan_exclusive() -> None:
    assert toggle_plan([RED, GREEN], [BLUE], [RED, BLUE], exclusive=True) == ([BLUE], [RED])
    assert toggle_plan([BLUE], [BLUE], [RED, BLUE], exclusive=True) == ([], [BLUE])
    assert toggle_plan([], [RED, BLUE], [RED, BLUE], exclusive=True) == ([RED], [])


def test_validate_panel_name() -> None:
    assert validate_panel_name(" Year ") == "year"
    for bad in ("", "has space", "x" * 33, "zażółć", "a/b"):
        with pytest.raises(UserFacingError):
            validate_panel_name(bad)


def test_validate_emoji() -> None:
    assert validate_emoji(None) is None
    assert validate_emoji("🔴") == "🔴"
    assert validate_emoji("<:flag:123456789012345678>") == "<:flag:123456789012345678>"
    for bad in ("abc", "<@123456789012345678>", "@everyone", "🔴" * 9):
        with pytest.raises(UserFacingError):
            validate_emoji(bad)


# --- clicks against the database ---------------------------------------------------------


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
def roles() -> dict[int, FakeRole]:
    return {
        RED: FakeRole(RED, name="red"),
        BLUE: FakeRole(BLUE, name="blue"),
        GREEN: FakeRole(GREEN, name="green"),
        MOD_ROLE: FakeRole(MOD_ROLE, name="mods"),
    }


@pytest.fixture
def guild(roles, bot_member) -> MagicMock:
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.owner_id = OWNER_ID
    guild.me = bot_member
    guild.get_role.side_effect = roles.get
    return guild


@pytest.fixture
def bot(db) -> SimpleNamespace:
    config = BotConfig.model_validate(
        {"roles": {"moderators": [MOD_ROLE], "board": [BOARD_ROLE], "member": MEMBER_ROLE}}
    )
    values = {"roles.member": MEMBER_ROLE, "roles.newcomer": None}
    return SimpleNamespace(
        db=db,
        config=config,
        home_guild_id=GUILD_ID,
        settings_store=SimpleNamespace(get=values.get),
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        get_channel=lambda channel_id: None,
    )


@pytest.fixture
def cog(bot) -> Roles:
    return Roles(bot)  # type: ignore[arg-type]


async def add_panel(db, *role_ids: int, exclusive: bool = False, message_id=MESSAGE_ID) -> int:
    async with db() as session, session.begin():
        panel = RolePanel(
            guild_id=GUILD_ID,
            name="colours",
            title="Colours",
            style="buttons",
            exclusive=exclusive,
            channel_id=1,
            message_id=message_id,
            created_by=OWNER_ID,
        )
        panel.entries = [
            RolePanelEntry(role_id=r, label=str(r), position=i) for i, r in enumerate(role_ids)
        ]
        session.add(panel)
    return panel.id


def make_interaction(guild, member, message_id: int = MESSAGE_ID) -> MagicMock:
    interaction = MagicMock()
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.user = member
    interaction.message = SimpleNamespace(id=message_id)
    interaction.response.send_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.is_done.return_value = False
    return interaction


async def test_button_click_adds_and_removes_role(cog, db, guild, roles) -> None:
    panel_id = await add_panel(db, RED, BLUE)
    member = make_member(20, top=1)
    await cog.toggle(make_interaction(guild, member), panel_id, RED)
    member.add_roles.assert_awaited_once_with(roles[RED], reason="Role panel")

    member = make_member(21, top=1, roles=[roles[RED]])
    await cog.toggle(make_interaction(guild, member), panel_id, RED)
    member.remove_roles.assert_awaited_once_with(roles[RED], reason="Role panel")
    member.add_roles.assert_not_awaited()


async def test_role_not_on_panel_is_rejected(cog, db, guild) -> None:
    panel_id = await add_panel(db, RED)
    member = make_member(20, top=1)
    with pytest.raises(UserFacingError):
        await cog.toggle(make_interaction(guild, member), panel_id, GREEN)
    member.add_roles.assert_not_awaited()


async def test_custom_id_on_other_message_is_rejected(cog, db, guild) -> None:
    panel_id = await add_panel(db, RED)
    member = make_member(20, top=1)
    with pytest.raises(UserFacingError, match="no longer active"):
        await cog.toggle(make_interaction(guild, member, message_id=123), panel_id, RED)
    with pytest.raises(UserFacingError, match="no longer active"):
        await cog.toggle(make_interaction(guild, member), panel_id + 100, RED)
    member.add_roles.assert_not_awaited()


async def test_role_that_became_dangerous_is_refused(cog, db, guild, roles) -> None:
    panel_id = await add_panel(db, RED)
    roles[RED].permissions = discord.Permissions(administrator=True)
    member = make_member(20, top=1)
    with pytest.raises(UserFacingError, match="cannot be self-assigned"):
        await cog.toggle(make_interaction(guild, member), panel_id, RED)
    member.add_roles.assert_not_awaited()


async def test_staff_role_on_panel_is_refused_on_click(cog, db, guild) -> None:
    # E.g. a role that was made a moderator role in config.yaml after it was added.
    panel_id = await add_panel(db, MOD_ROLE)
    member = make_member(20, top=1)
    with pytest.raises(UserFacingError):
        await cog.toggle(make_interaction(guild, member), panel_id, MOD_ROLE)
    member.add_roles.assert_not_awaited()


async def test_deleted_role_is_reported(cog, db, guild, roles) -> None:
    panel_id = await add_panel(db, RED)
    del roles[RED]
    with pytest.raises(UserFacingError, match="no longer exists"):
        await cog.toggle(make_interaction(guild, make_member(20, top=1)), panel_id, RED)


async def test_select_values_are_checked_against_database(cog, db, guild, roles) -> None:
    panel_id = await add_panel(db, RED, BLUE)
    member = make_member(20, top=1, roles=[roles[BLUE]])
    await cog.toggle(make_interaction(guild, member), panel_id, [str(RED), str(BLUE)])
    member.add_roles.assert_awaited_once_with(roles[RED], reason="Role panel")
    member.remove_roles.assert_awaited_once_with(roles[BLUE], reason="Role panel")

    forged = make_member(21, top=1)
    with pytest.raises(UserFacingError):
        await cog.toggle(make_interaction(guild, forged), panel_id, [str(MOD_ROLE)])
    forged.add_roles.assert_not_awaited()


async def test_exclusive_panel_swaps_roles(cog, db, guild, roles) -> None:
    panel_id = await add_panel(db, RED, BLUE, exclusive=True)
    member = make_member(20, top=1, roles=[roles[RED]])
    await cog.toggle(make_interaction(guild, member), panel_id, BLUE)
    member.add_roles.assert_awaited_once_with(roles[BLUE], reason="Role panel")
    member.remove_roles.assert_awaited_once_with(roles[RED], reason="Role panel")


async def test_toggle_cooldown(cog, db, guild) -> None:
    cog.toggle_cooldown = CooldownBucket(1, 60)
    panel_id = await add_panel(db, RED)
    member = make_member(20, top=1)
    await cog.toggle(make_interaction(guild, member), panel_id, RED)
    with pytest.raises(Exception, match="cooldown"):
        await cog.toggle(make_interaction(guild, member), panel_id, RED)


async def test_bot_without_manage_roles(cog, db, guild, bot_member) -> None:
    bot_member.guild_permissions = discord.Permissions.none()
    panel_id = await add_panel(db, RED)
    with pytest.raises(UserFacingError, match="Manage Roles"):
        await cog.toggle(make_interaction(guild, make_member(20, top=1)), panel_id, RED)


# --- commands ----------------------------------------------------------------------------


async def test_add_refuses_dangerous_and_reserved_roles(cog, db, guild, roles) -> None:
    await add_panel(db, RED)
    actor = make_member(OWNER_ID, top=60)
    dangerous = FakeRole(GREEN, permissions=discord.Permissions(ban_members=True))
    with pytest.raises(UserFacingError, match="elevated"):
        await cog.add.callback(cog, make_interaction(guild, actor), "colours", dangerous)
    with pytest.raises(UserFacingError, match="reserved for staff"):
        await cog.add.callback(cog, make_interaction(guild, actor), "colours", roles[MOD_ROLE])
    with pytest.raises(UserFacingError, match="reserved for staff"):
        member_role = FakeRole(MEMBER_ROLE)
        await cog.add.callback(cog, make_interaction(guild, actor), "colours", member_role)


async def test_add_and_remove_entries(cog, db, guild, roles) -> None:
    await add_panel(db, RED, message_id=None)
    actor = make_member(OWNER_ID, top=60)
    interaction = make_interaction(guild, actor)
    await cog.add.callback(cog, interaction, "colours", roles[BLUE], None, "🔵", None)
    with pytest.raises(UserFacingError, match="already"):
        await cog.add.callback(cog, interaction, "colours", roles[BLUE])
    async with db() as session:
        entries = (await session.scalars(select(RolePanelEntry))).all()
    assert [(e.role_id, e.label, e.emoji) for e in entries] == [
        (RED, str(RED), None),
        (BLUE, "blue", "🔵"),
    ]
    await cog.remove.callback(cog, interaction, "colours", roles[RED])
    async with db() as session:
        remaining = (await session.scalars(select(RolePanelEntry.role_id))).all()
    assert remaining == [BLUE]
    with pytest.raises(UserFacingError):
        await cog.remove.callback(cog, interaction, "colours", roles[RED])


async def test_create_rejects_duplicates(cog, db, guild) -> None:
    interaction = make_interaction(guild, make_member(OWNER_ID, top=60))
    await cog.create.callback(cog, interaction, "Year", "Year of study")
    with pytest.raises(UserFacingError, match="already exists"):
        await cog.create.callback(cog, interaction, "year", "Again")
    async with db() as session:
        panel = await session.scalar(select(RolePanel))
    assert panel is not None and panel.name == "year" and panel.message_id is None


# --- components --------------------------------------------------------------------------


async def test_build_panel_view_uses_custom_ids() -> None:
    entries = [RolePanelEntry(role_id=RED, label="Red", emoji="🔴", position=0)]
    panel = RolePanel(id=5, title="t", style="buttons", exclusive=False, entries=entries)
    view = build_panel_view(panel)
    assert [item.custom_id for item in view.children] == [button_custom_id(5, RED)]

    panel = RolePanel(id=5, title="t", style="select", exclusive=True, entries=entries)
    (select_item,) = build_panel_view(panel).children
    assert select_item.custom_id == select_custom_id(5)
    assert select_item.item.max_values == 1


async def test_dynamic_items_are_rebuilt_from_custom_id() -> None:
    match = RoleButton.__discord_ui_compiled_template__.fullmatch(button_custom_id(7, RED))
    item = await RoleButton.from_custom_id(MagicMock(), MagicMock(), match)
    assert (item.panel_id, item.role_id) == (7, RED)
    match = RoleSelect.__discord_ui_compiled_template__.fullmatch(select_custom_id(7))
    base = discord.ui.Select(options=[discord.SelectOption(label="x", value=str(RED))])
    select_item = await RoleSelect.from_custom_id(MagicMock(), base, match)
    assert select_item.panel_id == 7


async def test_run_panel_action_reports_errors_to_user() -> None:
    interaction = MagicMock()
    interaction.guild_id = GUILD_ID
    interaction.user.id = 20
    interaction.client.home_guild_id = GUILD_ID
    interaction.client.modules.is_enabled_for.return_value = True
    interaction.client.cooldowns.buttons = CooldownBucket(5, 5)
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()

    async def fail(cog) -> None:
        raise UserFacingError("Nope.")

    await run_panel_action(interaction, fail)
    interaction.response.send_message.assert_awaited_once_with("Nope.", ephemeral=True)


async def test_run_panel_action_blocks_disabled_module() -> None:
    interaction = MagicMock()
    interaction.guild_id = GUILD_ID
    interaction.client.home_guild_id = GUILD_ID
    interaction.client.modules.is_enabled_for.return_value = False
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()
    action = AsyncMock()
    await run_panel_action(interaction, action)
    action.assert_not_awaited()
    message = interaction.response.send_message.await_args.args[0]
    assert "roles module is disabled" in message


async def test_run_panel_action_ignores_other_guilds() -> None:
    interaction = MagicMock()
    interaction.guild_id = 1234
    interaction.client.home_guild_id = GUILD_ID
    interaction.response.send_message = AsyncMock()
    action = AsyncMock()
    await run_panel_action(interaction, action)
    action.assert_not_awaited()
    interaction.response.send_message.assert_not_awaited()
