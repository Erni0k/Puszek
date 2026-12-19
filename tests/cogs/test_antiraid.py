from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from bot.cogs.antiraid import backup as bk
from bot.cogs.antiraid import cog as antiraid_cog
from bot.cogs.antiraid.cog import Antiraid, removable_roles
from bot.cogs.antiraid.detectors import (
    ActionLimiter,
    JoinSpikeDetector,
    is_trusted,
    security_alert,
)
from bot.config import BotConfig
from bot.core.errors import CooldownActiveError, UserFacingError
from bot.core.permissions import staff_checks
from bot.utils.channels import CHANNEL_OBFUSCATED, HIDDEN_CHANNEL_NAME

NOW = datetime(2026, 12, 7, 3, 0, tzinfo=UTC)
GUILD_ID = 42
OWNER_ID = 1
BOT_ID = 99
BOARD_ROLE = 100000000000000600
ALERT_CHANNEL = 300000000000000050
A = discord.AuditLogAction


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


# --- detectors ---------------------------------------------------------------------------


def test_join_spike_fires_once() -> None:
    clock = Clock()
    detector = JoinSpikeDetector(clock)
    for i in range(9):
        assert detector.record(i, count=10, window=60) is None
        clock.now += 5
    raiders = detector.record(9, count=10, window=60)
    assert raiders == list(range(10))
    # Still raiding: no repeated alert during the cooldown.
    assert detector.record(10, count=10, window=60) is None


def test_join_spike_needs_joins_inside_window() -> None:
    clock = Clock()
    detector = JoinSpikeDetector(clock)
    for i in range(20):
        assert detector.record(i, count=10, window=60) is None
        clock.now += 7  # 10 joins take 63 s
    detector.reset()
    assert detector.record(1, count=1, window=60) == [1]


def test_rejoining_account_is_not_a_spike() -> None:
    detector = JoinSpikeDetector(Clock())
    for _ in range(50):
        assert detector.record(1, count=3, window=60) is None
    assert detector.record(2, count=3, window=60) is None
    assert detector.record(3, count=3, window=60) == [1, 2, 3]


def test_action_limiter() -> None:
    clock = Clock()
    limiter = ActionLimiter(clock)
    for _ in range(5):
        assert not limiter.record(7, limit=5, window=60)
    assert limiter.record(7, limit=5, window=60)
    assert not limiter.record(7, limit=5, window=60)  # responds only once
    assert limiter.count(7, 60) == 7
    assert not limiter.record(8, limit=5, window=60)
    clock.now += 120
    assert not limiter.record(7, limit=5, window=60)


def test_is_trusted() -> None:
    kwargs = {"owner_id": OWNER_ID, "bot_id": BOT_ID, "trusted_ids": [55]}
    assert is_trusted(OWNER_ID, **kwargs)
    assert is_trusted(BOT_ID, **kwargs)
    assert is_trusted(55, **kwargs)
    assert not is_trusted(56, **kwargs)


def entry(action, target_id=5, before=None, after=None) -> SimpleNamespace:
    return SimpleNamespace(
        action=action,
        target=SimpleNamespace(id=target_id),
        before=before or SimpleNamespace(),
        after=after or SimpleNamespace(),
    )


ADMIN = discord.Permissions(administrator=True)
PLAIN = discord.Permissions(send_messages=True)


def test_security_alerts() -> None:
    assert security_alert(entry(A.bot_add)).title == "Bot added"
    webhook = entry(A.webhook_create, after=SimpleNamespace(channel=SimpleNamespace(id=9)))
    assert "<#9>" in security_alert(webhook).detail
    assert security_alert(entry(A.role_create, after=SimpleNamespace(permissions=ADMIN)))
    assert security_alert(entry(A.role_create, after=SimpleNamespace(permissions=PLAIN))) is None
    gained = entry(
        A.role_update,
        before=SimpleNamespace(permissions=PLAIN),
        after=SimpleNamespace(permissions=ADMIN),
    )
    assert security_alert(gained).title == "Administrator added to a role"
    renamed = entry(A.role_update, after=SimpleNamespace(name="x"))
    assert security_alert(renamed) is None
    assert security_alert(entry(A.channel_create)) is None


def test_admin_role_given_to_member() -> None:
    roles = {10: SimpleNamespace(permissions=ADMIN), 11: SimpleNamespace(permissions=PLAIN)}
    given = entry(A.member_role_update, after=SimpleNamespace(roles=[discord.Object(10)]))
    alert = security_alert(given, roles.get)
    assert alert is not None and "<@&10>" in alert.detail
    harmless = entry(A.member_role_update, after=SimpleNamespace(roles=[discord.Object(11)]))
    assert security_alert(harmless, roles.get) is None
    removed = entry(A.member_role_update, before=SimpleNamespace(roles=[discord.Object(10)]))
    assert security_alert(removed, roles.get) is None


# --- fakes -------------------------------------------------------------------------------


class FakeRole:
    def __init__(self, role_id: int, position: int, *, managed=False, default=False, perms=0):
        self.id = role_id
        self.name = f"role{role_id}"
        self.position = position
        self.managed = managed
        self._default = default
        self.permissions = discord.Permissions(perms)
        self.colour = discord.Colour(0)
        self.hoist = False
        self.mentionable = False
        self.edit = AsyncMock()

    def is_default(self) -> bool:
        return self._default

    def __lt__(self, other: FakeRole) -> bool:
        return self.position < other.position

    def __ge__(self, other: FakeRole) -> bool:
        return self.position >= other.position


def test_removable_roles() -> None:
    everyone = FakeRole(GUILD_ID, 0, default=True)
    low = FakeRole(2, 1)
    managed = FakeRole(3, 2, managed=True)
    high = FakeRole(4, 9)
    bot_member = SimpleNamespace(top_role=FakeRole(5, 5))
    member = SimpleNamespace(roles=[everyone, low, managed, high])
    assert removable_roles(member, bot_member) == [low]  # type: ignore[arg-type]


def role_obj(role_id: int) -> discord.Object:
    return discord.Object(role_id, type=discord.Role)


def make_channel(channel_id, name, kind="text", category_id=None, overwrites=None, flags=0):
    return SimpleNamespace(
        flags=discord.ChannelFlags._from_value(flags),
        id=channel_id,
        name=name,
        type=getattr(discord.ChannelType, kind),
        position=0,
        category_id=category_id,
        topic="topic" if kind == "text" else None,
        nsfw=False,
        slowmode_delay=0,
        bitrate=None,
        user_limit=None,
        overwrites=overwrites or {},
    )


def hide(channel: SimpleNamespace) -> None:
    """What Discord sends once the bot loses View Channel on ``channel``."""
    channel.name = HIDDEN_CHANNEL_NAME
    channel.flags = discord.ChannelFlags._from_value(CHANNEL_OBFUSCATED)
    channel.overwrites = {role_obj(GUILD_ID): discord.PermissionOverwrite(view_channel=False)}


def deny_send() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(send_messages=False)


def make_guild() -> SimpleNamespace:
    everyone = FakeRole(GUILD_ID, 0, default=True, perms=PLAIN.value)
    member_role = FakeRole(200, 1, perms=PLAIN.value)
    top = FakeRole(BOT_ID + 1, 10, managed=True)
    channels = [
        make_channel(10, "info", "category"),
        make_channel(11, "general", category_id=10, overwrites={role_obj(200): deny_send()}),
        make_channel(12, "voice", "voice", category_id=10),
    ]
    return SimpleNamespace(
        id=GUILD_ID,
        name="Club",
        owner_id=OWNER_ID,
        roles=[everyone, member_role, top],
        channels=channels,
        me=SimpleNamespace(
            id=BOT_ID,
            top_role=top,
            guild_permissions=discord.Permissions(manage_roles=True, manage_channels=True) | PLAIN,
        ),
    )


# --- backups -----------------------------------------------------------------------------


def test_snapshot_round_trip(tmp_path) -> None:
    snapshot = bk.snapshot_guild(make_guild(), NOW)  # type: ignore[arg-type]
    assert [r.id for r in snapshot.roles] == [GUILD_ID, 200, BOT_ID + 1]
    general = snapshot.channel(11)
    assert general is not None and general.type == "text" and general.category_id == 10
    assert general.overwrites[0].type == "role"
    assert general.overwrites[0].deny == discord.Permissions(send_messages=True).value

    path = bk.save_backup(snapshot, tmp_path)
    assert path.name == "backup-20261207-030000.json"
    assert bk.load_backup(tmp_path, path.name) == snapshot


def test_snapshot_skips_hidden_channels(tmp_path) -> None:
    guild = make_guild()
    hide(guild.channels[1])
    snapshot = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    assert [c.id for c in snapshot.channels] == [10, 12]
    assert snapshot.hidden_channels == [11]
    assert snapshot.version == 2
    path = bk.save_backup(snapshot, tmp_path)
    assert bk.load_backup(tmp_path, path.name).hidden_channels == [11]


def test_version_1_backup_still_loads(tmp_path) -> None:
    guild = make_guild()
    hide(guild.channels[1])
    data = bk.snapshot_guild(guild, NOW).model_dump(mode="json")  # type: ignore[arg-type]
    # Version 1 had no hidden_channels and saved hidden channels like real ones.
    del data["hidden_channels"]
    data["version"] = 1
    data["channels"].insert(
        1, {"id": 11, "name": HIDDEN_CHANNEL_NAME, "type": "text", "category_id": 10}
    )
    name = "backup-20261207-030000.json"
    (tmp_path / name).write_text(json.dumps(data), encoding="utf-8")

    backup = bk.load_backup(tmp_path, name)
    assert backup.version == 1 and backup.hidden_channels == []
    assert backup.hidden_channel_ids() == {11}

    # The bot sees the channel again: the placeholder must not rename it or reset its
    # permissions.
    guild = make_guild()
    plan = bk.plan_restore(backup, bk.snapshot_guild(guild, NOW))  # type: ignore[arg-type]
    assert plan.empty
    assert plan.skipped == ["channel 11 (hidden from the bot)"]
    assert plan.extra_channels == []

    # Gone now: not recreated under the placeholder name.
    guild.channels = [c for c in guild.channels if c.id != 11]
    plan = bk.plan_restore(backup, bk.snapshot_guild(guild, NOW))  # type: ignore[arg-type]
    assert plan.recreate_channels == []


def test_channel_named_like_the_placeholder_is_restored() -> None:
    guild = make_guild()
    guild.channels[1].name = HIDDEN_CHANNEL_NAME
    backup = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    assert backup.hidden_channel_ids() == set()
    guild.channels = [c for c in guild.channels if c.id != 11]
    plan = bk.plan_restore(backup, bk.snapshot_guild(guild, NOW))  # type: ignore[arg-type]
    assert [c.id for c in plan.recreate_channels] == [11]
    assert plan.skipped == []


def test_plan_restore_skips_channel_hidden_now() -> None:
    guild = make_guild()
    backup = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    hide(guild.channels[1])
    plan = bk.plan_restore(backup, bk.snapshot_guild(guild, NOW))  # type: ignore[arg-type]
    # Missing from the current snapshot, but not deleted: no duplicate, no edit.
    assert plan.recreate_channels == [] and plan.update_channels == []
    assert plan.empty
    assert plan.skipped == ["channel 11 (hidden from the bot)"]


def test_plan_restore_skips_channel_hidden_in_backup() -> None:
    guild = make_guild()
    hide(guild.channels[1])
    backup = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    visible = make_guild()
    visible.channels[1].name = "renamed"
    plan = bk.plan_restore(backup, bk.snapshot_guild(visible, NOW))  # type: ignore[arg-type]
    assert plan.empty
    assert plan.extra_channels == []  # it existed at backup time
    assert plan.skipped == ["channel 11 (hidden from the bot)"]
    # Deleted since: nothing to recreate it from.
    visible.channels = [c for c in visible.channels if c.id != 11]
    plan = bk.plan_restore(backup, bk.snapshot_guild(visible, NOW))  # type: ignore[arg-type]
    assert plan.recreate_channels == [] and plan.empty


def test_list_and_prune(tmp_path) -> None:
    snapshot = bk.snapshot_guild(make_guild(), NOW)  # type: ignore[arg-type]
    for hour in range(5):
        bk.save_backup(snapshot.model_copy(update={"created_at": NOW.replace(hour=hour)}), tmp_path)
    (tmp_path / "notes.txt").write_text("x")
    names = bk.list_backups(tmp_path)
    assert len(names) == 5 and names[0] == "backup-20261207-040000.json"
    removed = bk.prune_backups(tmp_path, 2)
    assert len(removed) == 3
    assert bk.list_backups(tmp_path) == names[:2]
    assert bk.list_backups(tmp_path / "missing") == []


@pytest.mark.parametrize("name", ["../secret.json", "backup-1.json", "backup-20261207-030000.txt"])
def test_load_rejects_bad_names(tmp_path, name: str) -> None:
    with pytest.raises(bk.BackupError):
        bk.load_backup(tmp_path, name)


def test_load_rejects_invalid_files(tmp_path) -> None:
    name = "backup-20261207-030000.json"
    with pytest.raises(bk.BackupError, match="does not exist"):
        bk.load_backup(tmp_path, name)
    (tmp_path / name).write_text("{not json")
    with pytest.raises(bk.BackupError, match="invalid"):
        bk.load_backup(tmp_path, name)
    (tmp_path / name).write_text('{"guild_id": "x"}')
    with pytest.raises(bk.BackupError, match="invalid"):
        bk.load_backup(tmp_path, name)


def test_plan_restore_after_nuke() -> None:
    guild = make_guild()
    backup = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    # The nuke: the member role and #general are gone, the voice channel was renamed,
    # @everyone got more permissions and someone created a new role.
    guild.roles = [r for r in guild.roles if r.id != 200]
    guild.roles[0].permissions = discord.Permissions(send_messages=True, mention_everyone=True)
    guild.roles.append(FakeRole(300, 2))
    guild.channels = [c for c in guild.channels if c.id != 11]
    guild.channels[1].name = "hacked"
    current = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]

    plan = bk.plan_restore(backup, current)
    assert [r.id for r in plan.recreate_roles] == [200]
    assert [(r.id, f) for r, f in plan.update_roles] == [(GUILD_ID, ["permissions"])]
    assert [c.id for c in plan.recreate_channels] == [11]
    assert [(c.id, f) for c, f in plan.update_channels] == [(12, ["name"])]
    assert plan.extra_roles == [300]
    assert not plan.empty
    assert any("general" in line for line in plan.lines())


def test_plan_restore_no_changes_and_overwrite_change() -> None:
    guild = make_guild()
    backup = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    assert bk.plan_restore(backup, backup).empty
    guild.channels[1].overwrites = {}
    plan = bk.plan_restore(backup, bk.snapshot_guild(guild, NOW))  # type: ignore[arg-type]
    assert [(c.id, f) for c, f in plan.update_channels] == [(11, ["permissions"])]


def test_plan_skips_managed_roles() -> None:
    guild = make_guild()
    backup = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    guild.roles = [r for r in guild.roles if not r.managed]
    plan = bk.plan_restore(backup, bk.snapshot_guild(guild, NOW))  # type: ignore[arg-type]
    assert plan.recreate_roles == [] and len(plan.skipped) == 1


def test_build_overwrites_maps_roles_and_masks_permissions() -> None:
    allowed = discord.Permissions(send_messages=True).value
    channel = bk.ChannelData(
        id=1,
        name="x",
        type="text",
        overwrites=[
            bk.OverwriteData(
                id=200,
                type="role",
                allow=discord.Permissions(administrator=True, send_messages=True).value,
                deny=0,
            ),
            bk.OverwriteData(id=7, type="member", allow=0, deny=allowed),
        ],
    )
    result = bk.build_overwrites(channel, {200: 201}, allowed)
    targets = {t.id: (t.type, o) for t, o in result.items()}
    assert targets[201][0] is discord.Role
    assert targets[201][1].send_messages is True
    assert targets[201][1].administrator is None  # the bot lacks it
    assert targets[7][0] is discord.Member and targets[7][1].send_messages is False


async def test_apply_restore() -> None:
    guild = make_guild()
    backup = bk.snapshot_guild(guild, NOW)  # type: ignore[arg-type]
    guild.roles = [r for r in guild.roles if r.id != 200]
    guild.roles[0].permissions = ADMIN
    guild.channels = [c for c in guild.channels if c.id != 11]
    plan = bk.plan_restore(backup, bk.snapshot_guild(guild, NOW))  # type: ignore[arg-type]

    category = MagicMock(spec=discord.CategoryChannel)
    category.id = 10
    guild.create_role = AsyncMock(return_value=SimpleNamespace(id=201))
    guild.create_text_channel = AsyncMock(
        side_effect=discord.HTTPException(MagicMock(status=403), "no")
    )
    guild.get_role = {r.id: r for r in guild.roles}.get
    guild.get_channel = {10: category}.get

    report = await bk.apply_restore(guild, plan, "test")  # type: ignore[arg-type]
    assert guild.create_role.await_args.kwargs["name"] == "role200"
    everyone_edit = guild.roles[0].edit.await_args.kwargs
    assert everyone_edit["permissions"] == PLAIN
    assert "name" not in everyone_edit
    assert len(report.done) == 2
    assert report.failed == ["recreate channel general (HTTP 403)"]
    kwargs = guild.create_text_channel.await_args.kwargs
    assert kwargs["category"] is category
    assert [t.id for t in kwargs["overwrites"]] == [201]  # recreated role ID


# --- cog ---------------------------------------------------------------------------------


@pytest.fixture
def setup(tmp_path, monkeypatch):
    config = BotConfig.model_validate(
        {
            "roles": {"board": [BOARD_ROLE]},
            "antiraid": {"backup_dir": str(tmp_path), "trusted_ids": [55], "nuke_action_limit": 2},
        }
    )
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild = SimpleNamespace(id=GUILD_ID)
    channel.send = AsyncMock()
    settings = {
        "thresholds.raid_join_count": 3,
        "thresholds.raid_join_window_seconds": 10,
        "channels.alerts": ALERT_CHANNEL,
        "channels.mod_log": None,
    }
    bot = SimpleNamespace(
        config=config,
        home_guild_id=GUILD_ID,
        settings_store=SimpleNamespace(get=settings.get),
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        get_channel=lambda i: channel if i == ALERT_CHANNEL else None,
    )
    service = SimpleNamespace(lockdown=AsyncMock(return_value=SimpleNamespace(changed=[1, 2, 3])))
    monkeypatch.setattr(antiraid_cog, "get_moderation", lambda _bot: service)
    clock = Clock()
    cog = Antiraid(bot, clock=clock, now=lambda: NOW)  # type: ignore[arg-type]
    return SimpleNamespace(cog=cog, bot=bot, channel=channel, service=service, clock=clock)


def guild_stub(**extra) -> SimpleNamespace:
    me = SimpleNamespace(id=BOT_ID, top_role=FakeRole(BOT_ID + 1, 10))
    return SimpleNamespace(id=GUILD_ID, owner_id=OWNER_ID, me=me, **extra)


async def test_raid_triggers_lockdown_and_pings_board(setup) -> None:
    guild = guild_stub()
    for i in range(3):
        await setup.cog.on_member_join(SimpleNamespace(id=i, guild=guild))
    setup.service.lockdown.assert_awaited_once()
    assert "3 joins in 10 s" in setup.service.lockdown.await_args.kwargs["reason"]
    sent = setup.channel.send.await_args.kwargs
    assert sent["content"] == f"<@&{BOARD_ROLE}>"
    assert [r.id for r in sent["allowed_mentions"].roles] == [BOARD_ROLE]
    assert sent["allowed_mentions"].everyone is False
    assert sent["embed"].title == "Raid detected"


async def test_raid_when_lockdown_already_active(setup) -> None:
    setup.service.lockdown.side_effect = UserFacingError("A server lockdown is already active.")
    guild = guild_stub()
    await setup.cog.handle_raid(guild, [1, 2, 3], 3, 10)  # type: ignore[arg-type]
    embed = setup.channel.send.await_args.kwargs["embed"]
    assert "already active" in str(embed.fields[1].value)


async def test_anti_nuke_strips_roles_over_limit(setup) -> None:
    low, high = FakeRole(2, 1), FakeRole(3, 20)
    member = SimpleNamespace(
        id=7, bot=False, roles=[FakeRole(GUILD_ID, 0, default=True), low, high]
    )
    member.remove_roles = AsyncMock()
    guild = guild_stub(get_member={7: member}.get, get_role=lambda _i: None)
    for _ in range(2):
        await setup.cog.on_audit_log_entry_create(
            SimpleNamespace(guild=guild, user_id=7, action=A.channel_delete, target=None)
        )
    member.remove_roles.assert_not_awaited()
    await setup.cog.on_audit_log_entry_create(
        SimpleNamespace(guild=guild, user_id=7, action=A.ban, target=None)
    )
    assert member.remove_roles.await_args.args == (low,)
    embed = setup.channel.send.await_args.kwargs["embed"]
    assert "Anti-nuke" in embed.title
    assert "1 roles could not be removed" in str(embed.fields[2].value)


async def test_anti_nuke_counts_actions_run_through_the_bot(setup) -> None:
    member = SimpleNamespace(id=7, bot=False, roles=[FakeRole(2, 1)], remove_roles=AsyncMock())
    guild = guild_stub(get_member={7: member}.get)
    for _ in range(2):
        await setup.cog.on_staff_destructive_action(guild, member, "banned")  # type: ignore[arg-type]
    member.remove_roles.assert_not_awaited()
    await setup.cog.on_staff_destructive_action(guild, member, "banned")  # type: ignore[arg-type]
    member.remove_roles.assert_awaited_once()


async def test_anti_nuke_ignores_trusted(setup) -> None:
    guild = guild_stub(get_member=lambda _i: None, get_role=lambda _i: None)
    for actor in (OWNER_ID, BOT_ID, 55):
        for _ in range(5):
            await setup.cog.track_destructive(guild, actor, "role deleted")  # type: ignore[arg-type]
    setup.channel.send.assert_not_awaited()


async def test_audit_alert_for_bot_add(setup) -> None:
    guild = guild_stub(get_role=lambda _i: None)
    await setup.cog.on_audit_log_entry_create(
        SimpleNamespace(
            guild=guild,
            user_id=7,
            action=A.bot_add,
            target=SimpleNamespace(id=8),
            before=SimpleNamespace(),
            after=SimpleNamespace(),
        )
    )
    assert setup.channel.send.await_args.kwargs["embed"].title == "Bot added"


async def test_disabled_module_ignores_events(setup) -> None:
    setup.bot.modules.is_enabled_for = lambda obj: False
    guild = guild_stub()
    for i in range(5):
        await setup.cog.on_member_join(SimpleNamespace(id=i, guild=guild))
    setup.service.lockdown.assert_not_awaited()


async def test_restore_is_owner_only(setup) -> None:
    interaction = SimpleNamespace(
        guild=SimpleNamespace(owner_id=OWNER_ID), user=SimpleNamespace(id=2)
    )
    with pytest.raises(UserFacingError, match="owner"):
        setup.cog.require_owner(interaction)  # type: ignore[arg-type]
    interaction.user.id = OWNER_ID
    assert setup.cog.require_owner(interaction) is interaction.guild  # type: ignore[arg-type]


async def test_take_backup_and_plan(setup, tmp_path) -> None:
    guild = make_guild()
    name = bk.backup_name((await setup.cog.take_backup(guild)).created_at)
    assert (tmp_path / name).is_file()
    plan = await setup.cog.load_plan(guild, name)
    assert plan.empty
    other = make_guild()
    other.id = 1234
    with pytest.raises(UserFacingError, match="another server"):
        await setup.cog.load_plan(other, name)
    with pytest.raises(UserFacingError):
        await setup.cog.load_plan(guild, "../../etc/passwd")


async def test_manual_backups_are_rate_limited() -> None:
    command = antiraid_cog.Antiraid.backup_create
    (cooldown,) = [check for check in command.checks if check not in staff_checks(command)]
    interaction = SimpleNamespace(user=SimpleNamespace(id=1))
    assert await cooldown(interaction) and await cooldown(interaction)
    with pytest.raises(CooldownActiveError):
        await cooldown(interaction)


def active_bot(setup, guild) -> None:
    setup.bot.get_guild = lambda guild_id: guild if guild_id == GUILD_ID else None
    guild.id = GUILD_ID


async def test_daily_backup_reports_hidden_channels(setup, tmp_path) -> None:
    guild = make_guild()
    hide(guild.channels[1])
    hide(guild.channels[2])
    active_bot(setup, guild)
    await setup.cog.backup_task.coro(setup.cog)
    assert len(bk.list_backups(tmp_path)) == 1
    sent = setup.channel.send.await_args.kwargs
    embed = sent["embed"]
    assert embed.title == "Backup skipped hidden channels"
    assert "2 channels" in str(embed.fields[0].value)
    assert str(embed.fields[1].value) == "11, 12"
    assert sent["content"] is None  # daily, so no ping
    assert sent["allowed_mentions"].roles == []


async def test_daily_backup_without_hidden_channels_is_silent(setup, tmp_path) -> None:
    guild = make_guild()
    active_bot(setup, guild)
    await setup.cog.backup_task.coro(setup.cog)
    assert len(bk.list_backups(tmp_path)) == 1
    setup.channel.send.assert_not_awaited()


async def test_manual_backup_mentions_hidden_channels(setup) -> None:
    guild = make_guild()
    hide(guild.channels[1])
    interaction = SimpleNamespace(guild=guild, response=SimpleNamespace(send_message=AsyncMock()))
    await antiraid_cog.Antiraid.backup_create.callback(setup.cog, interaction)
    embed = interaction.response.send_message.await_args.kwargs["embed"]
    assert "`backup-20261207-030000.json`" in embed.description
    assert "1 channels the bot cannot see were skipped" in embed.description
