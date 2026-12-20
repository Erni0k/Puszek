from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from bot.cogs.admin.cog import Admin, ConfigGroup, format_value, setting_choices
from bot.config import BotConfig
from bot.core.administration import resolve_value
from bot.core.errors import UserFacingError
from bot.core.permissions import StaffCheck, StaffLevel, staff_checks
from bot.core.settings import SPECS, SettingError

OWNER_ID = 1
CHANNEL_ID = 123456789012345678
ROLE_ID = 223456789012345678


def make_member(member_id: int, top: int) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.top_role = top
    return member


def make_role(position: int, perms: discord.Permissions | None = None) -> MagicMock:
    role = MagicMock()
    role.permissions = perms or discord.Permissions.none()
    role.managed = False
    role.is_default.return_value = False
    role.__ge__ = lambda self, other: position >= other
    return role


def make_channel(guild, *, can_send: bool = True) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild = guild
    perms = discord.Permissions(view_channel=True, send_messages=can_send, embed_links=True)
    channel.permissions_for.return_value = perms
    return channel


@pytest.fixture
def guild() -> MagicMock:
    guild = MagicMock()
    guild.id = 42
    guild.owner_id = OWNER_ID
    guild.me = make_member(99, top=50)
    guild.get_channel.return_value = None
    guild.get_role.return_value = None
    for member in (guild.me,):
        member.guild = guild
    return guild


@pytest.fixture
def admin(guild) -> MagicMock:
    actor = make_member(10, top=20)
    actor.guild = guild
    return actor


def test_set_channel(guild, admin) -> None:
    guild.get_channel.return_value = make_channel(guild)
    value = resolve_value(SPECS["channels.mod_log"], f"<#{CHANNEL_ID}>", guild, admin, set())
    assert value == CHANNEL_ID
    guild.get_channel.assert_called_with(CHANNEL_ID)


def test_set_channel_missing_or_wrong_type(guild, admin) -> None:
    with pytest.raises(SettingError):
        resolve_value(SPECS["channels.mod_log"], str(CHANNEL_ID), guild, admin, set())
    guild.get_channel.return_value = MagicMock(spec=discord.VoiceChannel)
    with pytest.raises(SettingError):
        resolve_value(SPECS["channels.mod_log"], str(CHANNEL_ID), guild, admin, set())


def test_set_channel_bot_cannot_send(guild, admin) -> None:
    guild.get_channel.return_value = make_channel(guild, can_send=False)
    with pytest.raises(SettingError, match="Send Messages"):
        resolve_value(SPECS["channels.mod_log"], str(CHANNEL_ID), guild, admin, set())


def test_set_channel_from_other_guild(guild, admin) -> None:
    guild.get_channel.return_value = make_channel(SimpleNamespace(id=7))
    with pytest.raises(SettingError):
        resolve_value(SPECS["channels.mod_log"], str(CHANNEL_ID), guild, admin, set())


def test_set_role(guild, admin) -> None:
    guild.get_role.return_value = make_role(5)
    assert resolve_value(SPECS["roles.member"], f"<@&{ROLE_ID}>", guild, admin, set()) == ROLE_ID


def test_cannot_grant_higher_role_via_config(guild, admin) -> None:
    guild.get_role.return_value = make_role(30)  # above the admin's own top role
    with pytest.raises(SettingError, match="below your highest role"):
        resolve_value(SPECS["roles.member"], str(ROLE_ID), guild, admin, set())


def test_cannot_configure_privileged_role(guild, admin) -> None:
    guild.get_role.return_value = make_role(5, discord.Permissions(ban_members=True))
    with pytest.raises(SettingError, match="elevated"):
        resolve_value(SPECS["roles.member"], str(ROLE_ID), guild, admin, set())


@pytest.mark.parametrize("staff", ["board", "moderators"])
@pytest.mark.parametrize("key", ["roles.member", "roles.newcomer"])
async def test_cannot_configure_staff_role(guild, admin, staff, key) -> None:
    role = make_role(5)  # below the admin, no elevated permissions
    role.id = ROLE_ID
    guild.get_role.return_value = role
    bot = SimpleNamespace(
        config=BotConfig.model_validate({"roles": {staff: [ROLE_ID]}}),
        settings_store=SimpleNamespace(set=AsyncMock()),
    )
    group = ConfigGroup(SimpleNamespace(bot=bot))  # type: ignore[arg-type]
    interaction = MagicMock(guild=guild, user=admin)
    with pytest.raises(UserFacingError, match="reserved for staff"):
        await group.set_.callback(group, interaction, key, str(ROLE_ID))
    bot.settings_store.set.assert_not_awaited()


def test_set_unknown_role(guild, admin) -> None:
    with pytest.raises(SettingError):
        resolve_value(SPECS["roles.member"], str(ROLE_ID), guild, admin, set())


def test_clear_and_plain_values(guild, admin) -> None:
    assert resolve_value(SPECS["channels.mod_log"], "none", guild, admin, set()) is None
    assert resolve_value(SPECS["thresholds.spam_message_count"], "4", guild, admin, set()) == 4
    assert resolve_value(SPECS["messages.welcome"], "Hi!", guild, admin, set()) == "Hi!"
    with pytest.raises(SettingError):
        resolve_value(SPECS["thresholds.spam_message_count"], "lots", guild, admin, set())


def test_format_value() -> None:
    assert format_value(SPECS["channels.mod_log"], 5) == "<#5>"
    assert format_value(SPECS["roles.member"], 5) == "<@&5>"
    assert format_value(SPECS["roles.member"], None) == "not set"


def test_setting_choices() -> None:
    names = [c.value for c in setting_choices("log")]
    assert "channels.mod_log" in names
    assert all("log" in n for n in names)
    assert "roles.board" not in [c.value for c in setting_choices("roles")]


def test_commands_require_admin_on_every_subcommand() -> None:
    cog = Admin(MagicMock())
    groups = {cog.config_group.name: cog.config_group, cog.module_group.name: cog.module_group}
    assert set(groups) == {"config", "module"}
    assert {c.name for c in cog.config_group.commands} == {"view", "set", "reset"}
    assert {c.name for c in cog.module_group.commands} == {"list", "enable", "disable"}
    for group in groups.values():
        assert group.default_permissions == discord.Permissions(manage_guild=True)
        for command in group.commands:
            assert staff_checks(command) == [StaffCheck(StaffLevel.ADMIN)], command.name
