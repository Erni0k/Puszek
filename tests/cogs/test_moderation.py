from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from bot.cogs.moderation.cog import Moderation, parse_duration_option
from bot.cogs.moderation.models import ModCase, SavedOverwrite, TempBan
from bot.cogs.moderation.purge import PurgeFilter
from bot.cogs.moderation.service import (
    LOCK_PERMISSIONS,
    Action,
    ModerationService,
    audit_reason,
    escalation_step,
    is_own_ban,
    lock_overwrite,
    missing_lock_permissions,
)
from bot.cogs.moderation.views import (
    CaseView,
    HistoryView,
    ReasonModal,
    Subject,
    result_notes,
    result_view,
)
from bot.config import BotConfig, EscalationStep, ModerationConfig, load_bot_config
from bot.core.errors import MissingStaffLevelError, UserFacingError
from bot.core.permissions import staff_checks
from bot.db.base import Base, create_engine, create_session_factory
from bot.utils.cards import NO_MENTIONS
from bot.utils.time import parse_duration

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
GUILD_ID = 42
OWNER_ID = 1
BOT_ID = 99
MOD_ROLE = 500
BOARD_ROLE = 600


# --- fixtures ----------------------------------------------------------------------------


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


def make_member(member_id: int, top: int, guild, *, name: str | None = None) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.top_role = top
    member.guild = guild
    member.mention = f"<@{member_id}>"
    member.__str__.return_value = name or f"user{member_id}"
    member.send = AsyncMock()
    member.timeout = AsyncMock()
    member.kick = AsyncMock()
    member.is_timed_out.return_value = False
    return member


@pytest.fixture
def guild() -> MagicMock:
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.owner_id = OWNER_ID
    guild.name = "Club"
    guild.me = make_member(BOT_ID, 50, guild, name="Puszek")
    guild.ban = AsyncMock()
    guild.unban = AsyncMock()
    guild.fetch_ban = AsyncMock()
    return guild


@pytest.fixture
def bot(db) -> SimpleNamespace:
    config = BotConfig.model_validate({"roles": {"moderators": [MOD_ROLE]}})
    return SimpleNamespace(
        db=db,
        config=config,
        home_guild_id=GUILD_ID,
        modlog=SimpleNamespace(send=AsyncMock()),
        dispatch=MagicMock(),
        settings_store=SimpleNamespace(get=lambda key: None),
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(bot, clock) -> ModerationService:
    return ModerationService(bot, clock)


@pytest.fixture
def mod(guild) -> MagicMock:
    return make_member(10, 20, guild, name="mod")


@pytest.fixture
def target(guild) -> MagicMock:
    return make_member(20, 5, guild, name="troublemaker")


async def count_rows(db, model) -> int:
    async with db() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def all_cases(db) -> list[ModCase]:
    async with db() as session:
        return list(await session.scalars(select(ModCase).order_by(ModCase.id)))


# --- durations and config ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("90s", 90), ("10m", 600), ("1h30m", 5400), ("7d", 604800), ("2w", 1209600), ("1D 2H", 93600)],
)
def test_parse_duration(text: str, seconds: int) -> None:
    assert parse_duration(text) == timedelta(seconds=seconds)


@pytest.mark.parametrize("text", ["", "abc", "10", "0m", "5x", "1h-2m", "m10", "9" * 50])
def test_parse_duration_invalid(text: str) -> None:
    assert parse_duration(text) is None


def test_duration_option_error_message() -> None:
    with pytest.raises(UserFacingError, match="Invalid duration"):
        parse_duration_option("soon")


def test_default_escalation() -> None:
    steps = ModerationConfig().escalation
    assert [(s.warns, s.action, s.duration_minutes) for s in steps] == [
        (3, "timeout", 60),
        (5, "kick", None),
    ]


def test_escalation_config_is_sorted_and_validated() -> None:
    cfg = ModerationConfig.model_validate(
        {
            "escalation": [
                {"warns": 6, "action": "ban", "duration_minutes": 1440},
                {"warns": 2, "action": "timeout", "duration_minutes": 10},
            ]
        }
    )
    assert [s.warns for s in cfg.escalation] == [2, 6]
    with pytest.raises(ValidationError):
        EscalationStep(warns=3, action="timeout")  # timeout needs a duration
    with pytest.raises(ValidationError):
        EscalationStep(warns=3, action="timeout", duration_minutes=60 * 24 * 29)
    with pytest.raises(ValidationError):
        EscalationStep(warns=3, action="kick", duration_minutes=5)
    with pytest.raises(ValidationError):
        ModerationConfig.model_validate(
            {"escalation": [{"warns": 3, "action": "kick"}, {"warns": 3, "action": "kick"}]}
        )


def test_legacy_warns_before_timeout_still_accepted(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("thresholds:\n  warns_before_timeout: 3\n", encoding="utf-8")
    assert load_bot_config(path).thresholds.raid_join_count == 10


@pytest.mark.parametrize(
    ("count", "expected"),
    [(0, None), (2, None), (3, "timeout"), (4, "timeout"), (5, "kick"), (9, "kick")],
)
def test_escalation_step(count: int, expected: str | None) -> None:
    step = escalation_step(count, ModerationConfig().escalation)
    assert (step.action if step else None) == expected


def test_escalation_step_without_steps() -> None:
    assert escalation_step(10, []) is None


# --- permissions and hierarchy -----------------------------------------------------------


def interaction_for(user, guild) -> SimpleNamespace:
    return SimpleNamespace(
        user=user,
        guild=guild,
        guild_id=guild.id,
        client=SimpleNamespace(
            home_guild_id=GUILD_ID,
            config=BotConfig.model_validate(
                {"roles": {"moderators": [MOD_ROLE], "board": [BOARD_ROLE]}}
            ),
        ),
    )


@pytest.mark.parametrize(
    "name",
    [
        "warn",
        "timeout",
        "untimeout",
        "kick",
        "ban",
        "unban",
        "softban",
        "history",
        "note",
        "purge",
        "slowmode",
        "lock",
        "unlock",
        "lockdown",
        "unlockdown",
    ],
)
async def test_commands_require_moderator(name: str, guild) -> None:
    command = getattr(Moderation, name)
    regular = make_member(30, 1, guild)
    regular.roles = [SimpleNamespace(id=123)]
    with pytest.raises(MissingStaffLevelError):
        await _run_checks(command, interaction_for(regular, guild))

    moderator = make_member(31, 10, guild)
    moderator.roles = [SimpleNamespace(id=MOD_ROLE)]
    assert await _run_checks(command, interaction_for(moderator, guild))


async def test_case_subcommands_require_moderator(guild) -> None:
    regular = make_member(30, 1, guild)
    regular.roles = []
    for command in Moderation.case_group.commands:
        with pytest.raises(MissingStaffLevelError):
            await _run_checks(command, interaction_for(regular, guild))


async def _run_checks(command, interaction) -> bool:
    (check,) = staff_checks(command)
    return await check(interaction)


async def test_cannot_warn_higher_or_equal_role(service, guild, mod) -> None:
    senior = make_member(21, 20, guild)  # same top role as the moderator
    with pytest.raises(UserFacingError, match="highest role"):
        await service.warn(guild, mod, senior, "spam")
    assert await count_rows(service.db, ModCase) == 0
    senior.send.assert_not_awaited()


async def test_cannot_act_on_self_owner_or_bot(service, guild, mod) -> None:
    owner = make_member(OWNER_ID, 100, guild)
    with pytest.raises(UserFacingError, match="yourself"):
        await service.kick(guild, mod, mod, "x")
    with pytest.raises(UserFacingError, match="server owner"):
        await service.ban(guild, mod, owner, "x")
    with pytest.raises(UserFacingError, match="the bot"):
        await service.timeout(guild, mod, guild.me, timedelta(hours=1), "x")
    guild.ban.assert_not_awaited()


async def test_bot_role_must_be_above_target(service, guild) -> None:
    owner = make_member(OWNER_ID, 100, guild)
    high = make_member(22, 60, guild)  # above the bot (50)
    with pytest.raises(UserFacingError, match="bot's highest role"):
        await service.kick(guild, owner, high, "x")
    high.kick.assert_not_awaited()


async def test_owner_can_act_on_any_role_below_bot(service, guild) -> None:
    owner = make_member(OWNER_ID, 1, guild)  # owner with a low role still outranks
    member = make_member(23, 40, guild)
    await service.kick(guild, owner, member, "x")
    member.kick.assert_awaited_once()


async def test_ban_user_not_in_server(service, guild, mod) -> None:
    user = MagicMock(spec=discord.User)
    user.id = 777
    user.__str__.return_value = "outsider"
    user.send = AsyncMock()
    result = await service.ban(guild, mod, user, "raider")
    guild.ban.assert_awaited_once()
    user.send.assert_not_awaited()  # no DM to non-members
    assert result.dm_sent is None


# --- actions and cases -------------------------------------------------------------------


async def test_warn_creates_case_dm_and_log(service, bot, guild, mod, target) -> None:
    result = await service.warn(guild, mod, target, "spam in #general")
    case = result.case
    assert case.id == 1 and case.action == "warn" and case.user_id == target.id
    assert case.moderator_id == mod.id and case.reason == "spam in #general"
    assert result.dm_sent is True and case.dm_sent is True
    assert result.escalation is None

    embed = target.send.await_args.kwargs["embed"]
    assert "warned" in embed.title and "Club" in embed.title
    assert "board member" in embed.description
    assert any(f.value == "#1" for f in embed.fields)

    log_kwargs = bot.modlog.send.await_args.kwargs
    assert log_kwargs["title"] == "Case #1 | Warning"
    assert log_kwargs["user"] is target


async def test_dm_failure_is_recorded(service, guild, mod, target) -> None:
    target.send.side_effect = discord.Forbidden(MagicMock(status=403), "Cannot send")
    result = await service.warn(guild, mod, target, "spam")
    assert result.dm_sent is False
    assert (await all_cases(service.db))[0].dm_sent is False
    assert "could not be notified" in result_notes(result)[0]


async def test_kick_dm_is_sent_before_kick(service, guild, mod, target) -> None:
    order: list[str] = []
    target.send.side_effect = lambda **_: order.append("dm")
    target.kick.side_effect = lambda **_: order.append("kick")
    result = await service.kick(guild, mod, target, "rude")
    assert order == ["dm", "kick"]
    reason = target.kick.await_args.kwargs["reason"]
    assert reason.startswith(f"Case #{result.case.id}:") and "rude" in reason


async def test_failed_action_removes_case(service, guild, mod, target) -> None:
    target.kick.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
    with pytest.raises(discord.Forbidden):
        await service.kick(guild, mod, target, "rude")
    assert await count_rows(service.db, ModCase) == 0


async def test_timeout_limits(service, guild, mod, target) -> None:
    with pytest.raises(UserFacingError, match="28 days"):
        await service.timeout(guild, mod, target, timedelta(days=29), "x")
    result = await service.timeout(guild, mod, target, timedelta(hours=2), "x")
    assert target.timeout.await_args.args[0] == timedelta(hours=2)
    assert result.case.duration_seconds == 7200


async def test_untimeout_requires_timeout(service, guild, mod, target) -> None:
    with pytest.raises(UserFacingError, match="not timed out"):
        await service.untimeout(guild, mod, target, "x")
    target.is_timed_out.return_value = True
    await service.untimeout(guild, mod, target, "x")
    assert target.timeout.await_args.args[0] is None


async def test_softban_bans_then_unbans(service, guild, mod, target) -> None:
    result = await service.softban(guild, mod, target, "spam bot", delete_message_days=2)
    assert guild.ban.await_args.kwargs["delete_message_seconds"] == 2 * 86400
    guild.unban.assert_awaited_once()
    assert result.case.action == "softban"
    assert await count_rows(service.db, TempBan) == 0


async def test_unban_requires_existing_ban(service, guild, mod) -> None:
    user = discord.Object(id=555)
    guild.fetch_ban.side_effect = discord.NotFound(MagicMock(status=404), "Unknown Ban")
    with pytest.raises(UserFacingError, match="not banned"):
        await service.unban(guild, mod, user, "appeal accepted")
    guild.unban.assert_not_awaited()


async def test_case_edit_and_history(service, guild, mod, target) -> None:
    await service.warn(guild, mod, target, "first")
    note = await service.note(guild, mod, target, "watch this one")
    assert note.dm_sent is None
    target.send.assert_awaited_once()  # only the warning was sent

    edited = await service.edit_reason(guild, mod, 1, "first (edited)")
    assert edited.reason == "first (edited)" and edited.edited_by == mod.id
    with pytest.raises(UserFacingError, match="does not exist"):
        await service.edit_reason(guild, mod, 99, "x")

    cases = await service.cases_for(target.id)
    assert [c.action for c in cases] == ["note", "warn"]
    assert await service.action_counts(target.id) == {"note": 1, "warn": 1}


async def test_notes_and_unbans_check_the_target(service, guild, mod) -> None:
    senior = make_member(21, 30, guild)
    with pytest.raises(UserFacingError, match="highest role"):
        await service.note(guild, mod, senior, "x")
    with pytest.raises(UserFacingError, match="yourself"):
        await service.note(guild, mod, mod, "x")
    with pytest.raises(UserFacingError, match="yourself"):
        await service.unban(guild, mod, mod, "x")
    assert await count_rows(service.db, ModCase) == 0


async def test_cannot_edit_own_or_senior_case(service, guild, mod, target) -> None:
    senior = make_member(21, 30, guild)
    owner = make_member(OWNER_ID, 100, guild)
    guild.get_member.side_effect = {m.id: m for m in (mod, senior)}.get
    await service.warn(guild, owner, mod, "about the moderator")
    await service.warn(guild, owner, senior, "about a senior")
    await service.warn(guild, mod, target, "left the server since")
    with pytest.raises(UserFacingError, match="yourself"):
        await service.edit_reason(guild, mod, 1, "nothing happened")
    with pytest.raises(UserFacingError, match="highest role"):
        await service.edit_reason(guild, mod, 2, "nothing happened")
    await service.edit_reason(guild, mod, 3, "clearer reason")
    assert [c.reason for c in await all_cases(service.db)] == [
        "about the moderator",
        "about a senior",
        "clearer reason",
    ]


# --- escalation --------------------------------------------------------------------------


async def test_third_warning_times_out(service, guild, mod, target) -> None:
    for i in range(2):
        result = await service.warn(guild, mod, target, f"warn {i}")
        assert result.escalation is None
    result = await service.warn(guild, mod, target, "warn 3")
    assert result.escalation is not None
    auto = result.escalation.case
    assert auto.action == "timeout" and auto.automatic and auto.moderator_id == BOT_ID
    assert auto.duration_seconds == 3600
    assert "3 warnings in 30 days" in auto.reason
    assert target.timeout.await_args.args[0] == timedelta(hours=1)
    target.kick.assert_not_awaited()


async def test_fifth_warning_kicks(service, guild, mod, target) -> None:
    results = [await service.warn(guild, mod, target, "x") for _ in range(5)]
    assert [r.escalation.case.action if r.escalation else None for r in results] == [
        None,
        None,
        "timeout",
        "timeout",
        "kick",
    ]
    target.kick.assert_awaited_once()


async def test_destructive_actions_are_reported_with_the_real_actor(
    service, bot, guild, mod, target
) -> None:
    await service.note(guild, mod, target, "x")
    await service.timeout(guild, mod, target, timedelta(hours=1), "x")
    bot.dispatch.assert_not_called()
    await service.kick(guild, mod, target, "x")
    await service.ban(guild, mod, target, "x")
    await service.softban(guild, mod, target, "x")
    assert [c.args[0] for c in bot.dispatch.call_args_list] == ["staff_destructive_action"] * 3
    assert all(c.args[2] is mod for c in bot.dispatch.call_args_list)

    bot.dispatch.reset_mock()
    await service.kick(guild, guild.me, target, "automod")  # the bot on its own
    bot.dispatch.assert_not_called()


async def test_warn_escalation_counts_against_the_moderator(
    service, bot, guild, mod, target
) -> None:
    for _ in range(5):
        await service.warn(guild, mod, target, "x")  # the fifth warning kicks
    bot.dispatch.assert_called_once()
    assert bot.dispatch.call_args.args[2] is mod


async def test_old_warnings_do_not_count(service, guild, mod, target, clock) -> None:
    clock.now = NOW - timedelta(days=31)
    await service.warn(guild, mod, target, "old 1")
    await service.warn(guild, mod, target, "old 2")
    clock.now = NOW
    result = await service.warn(guild, mod, target, "new")
    assert result.escalation is None
    target.timeout.assert_not_awaited()


async def test_escalation_ban_step_is_temporary(bot, db, clock, guild, mod, target) -> None:
    bot.config = BotConfig.model_validate(
        {"moderation": {"escalation": [{"warns": 1, "action": "ban", "duration_minutes": 1440}]}}
    )
    service = ModerationService(bot, clock)
    result = await service.warn(guild, mod, target, "x")
    assert result.escalation.case.action == "ban"
    guild.ban.assert_awaited_once()
    async with db() as session:
        row = await session.scalar(select(TempBan))
    assert row.user_id == target.id
    assert row.expires_at.replace(tzinfo=UTC) == NOW + timedelta(days=1)


async def test_escalation_failure_keeps_warning(service, guild, mod, target) -> None:
    target.timeout.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
    for _ in range(2):
        await service.warn(guild, mod, target, "x")
    result = await service.warn(guild, mod, target, "x")
    assert result.escalation is None
    assert "HTTP 403" in result.escalation_error
    assert [c.action for c in await all_cases(service.db)] == ["warn", "warn", "warn"]


# --- temporary bans ----------------------------------------------------------------------


def ban_entry(user_id: int, reason: str | None) -> SimpleNamespace:
    user = MagicMock(spec=discord.User)
    user.id = user_id
    user.__str__.return_value = f"user{user_id}"
    return SimpleNamespace(user=user, reason=reason)


async def test_tempban_is_stored(service, guild, mod, target) -> None:
    result = await service.ban(guild, mod, target, "raid", duration=timedelta(days=7))
    async with service.db() as session:
        row = await session.scalar(select(TempBan))
    assert row.case_id == result.case.id
    assert row.expires_at.replace(tzinfo=UTC) == NOW + timedelta(days=7)


async def test_tempban_expires(service, bot, guild, mod, target, clock) -> None:
    result = await service.ban(guild, mod, target, "raid", duration=timedelta(hours=1))
    reason = guild.ban.await_args.kwargs["reason"]
    guild.fetch_ban.return_value = ban_entry(target.id, reason)

    clock.now = NOW + timedelta(minutes=59)
    assert await service.expire_tempbans(guild) == 0
    guild.unban.assert_not_awaited()

    clock.now = NOW + timedelta(hours=1)
    assert await service.expire_tempbans(guild) == 1
    assert guild.unban.await_args.args[0].id == target.id
    assert await count_rows(service.db, TempBan) == 0
    unban = (await all_cases(service.db))[-1]
    assert unban.action == "unban" and unban.automatic
    assert f"case #{result.case.id}" in unban.reason
    assert bot.modlog.send.await_args.kwargs["title"] == f"Case #{unban.id} | Unban"

    assert await service.expire_tempbans(guild) == 0  # nothing left


async def test_tempban_survives_restart(bot, db, guild, mod, target) -> None:
    before = ModerationService(bot, Clock(NOW))
    await before.ban(guild, mod, target, "raid", duration=timedelta(days=1))
    guild.fetch_ban.return_value = ban_entry(target.id, guild.ban.await_args.kwargs["reason"])

    # A new service instance (as after a restart) started long after the expiry.
    after = ModerationService(bot, Clock(NOW + timedelta(days=3)))
    assert await after.expire_tempbans(guild) == 1
    guild.unban.assert_awaited_once()


async def test_replaced_ban_is_not_lifted(service, guild, mod, target, clock) -> None:
    await service.ban(guild, mod, target, "raid", duration=timedelta(hours=1))
    guild.fetch_ban.return_value = ban_entry(target.id, "Banned by hand in Discord")
    clock.now = NOW + timedelta(hours=2)
    assert await service.expire_tempbans(guild) == 0
    guild.unban.assert_not_awaited()
    assert await count_rows(service.db, TempBan) == 0


async def test_already_unbanned_tempban_is_dropped(service, guild, mod, target, clock) -> None:
    await service.ban(guild, mod, target, "raid", duration=timedelta(hours=1))
    guild.fetch_ban.side_effect = discord.NotFound(MagicMock(status=404), "Unknown Ban")
    clock.now = NOW + timedelta(hours=2)
    assert await service.expire_tempbans(guild) == 0
    assert await count_rows(service.db, TempBan) == 0


async def test_failed_unban_is_retried(service, guild, mod, target, clock) -> None:
    await service.ban(guild, mod, target, "raid", duration=timedelta(hours=1))
    guild.fetch_ban.return_value = ban_entry(target.id, guild.ban.await_args.kwargs["reason"])
    guild.unban.side_effect = discord.HTTPException(MagicMock(status=500), "oops")
    clock.now = NOW + timedelta(hours=2)
    assert await service.expire_tempbans(guild) == 0
    assert await count_rows(service.db, TempBan) == 1

    guild.unban.side_effect = None
    assert await service.expire_tempbans(guild) == 1
    assert await count_rows(service.db, TempBan) == 0


async def test_permanent_ban_cancels_tempban(service, guild, mod, target) -> None:
    await service.ban(guild, mod, target, "raid", duration=timedelta(hours=1))
    await service.ban(guild, mod, target, "raid again")
    assert await count_rows(service.db, TempBan) == 0


async def test_unban_cancels_tempban(service, guild, mod, target) -> None:
    await service.ban(guild, mod, target, "raid", duration=timedelta(hours=1))
    await service.unban(guild, mod, target, "appeal accepted")
    assert await count_rows(service.db, TempBan) == 0


def test_own_ban_detection() -> None:
    actor = SimpleNamespace(__str__=lambda self: "mod")
    reason = audit_reason(12, "x" * 1000, actor)
    assert len(reason) <= 512
    assert is_own_ban(reason, 12)
    assert not is_own_ban(reason, 1)
    assert not is_own_ban(None, 12)


# --- locks -------------------------------------------------------------------------------


class FakeRole:
    def __init__(self, role_id: int) -> None:
        self.id = role_id

    def __hash__(self) -> int:
        return self.id

    def __eq__(self, other: object) -> bool:
        return isinstance(other, FakeRole) and other.id == self.id


class FakeChannel:
    def __init__(self, channel_id: int, guild, overwrites=None, visible=()) -> None:
        self.id = channel_id
        self.guild = guild
        self.overwrites = dict(overwrites or {})
        self.visible = set(visible)
        self.fail = False
        self.set_permissions = AsyncMock(side_effect=self._set_permissions)

    async def _set_permissions(self, role, *, overwrite, reason=None) -> None:
        if self.fail:
            raise discord.Forbidden(MagicMock(status=403), "Missing Permissions")
        if overwrite is None:
            self.overwrites.pop(role, None)
        else:
            self.overwrites[role] = overwrite

    def overwrites_for(self, role) -> discord.PermissionOverwrite:
        return self.overwrites.get(role, discord.PermissionOverwrite())

    def permissions_for(self, role) -> discord.Permissions:
        return discord.Permissions(view_channel=role.id in self.visible)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, FakeChannel) and other.id == self.id

    def __hash__(self) -> int:
        return self.id


def pair(overwrite: discord.PermissionOverwrite | None):
    return None if overwrite is None else tuple(p.value for p in overwrite.pair())


@pytest.fixture
def lock_guild(guild):
    everyone = FakeRole(GUILD_ID)
    member_role = FakeRole(700)
    staff = FakeRole(MOD_ROLE)
    guild.default_role = everyone
    roles = {r.id: r for r in (everyone, member_role, staff)}
    guild.get_role.side_effect = roles.get
    guild.me.guild_permissions = discord.Permissions(
        manage_roles=True, manage_channels=True, **dict.fromkeys(LOCK_PERMISSIONS, True)
    )
    general = FakeChannel(
        1,
        guild,
        overwrites={everyone: discord.PermissionOverwrite(embed_links=False, send_messages=True)},
        visible={everyone.id, member_role.id},
    )
    members_only = FakeChannel(
        2,
        guild,
        overwrites={
            everyone: discord.PermissionOverwrite(view_channel=False),
            member_role: discord.PermissionOverwrite(view_channel=True),
        },
        visible={member_role.id},
    )
    staff_room = FakeChannel(
        3,
        guild,
        overwrites={
            everyone: discord.PermissionOverwrite(view_channel=False),
            staff: discord.PermissionOverwrite(view_channel=True),
        },
        visible={staff.id},
    )
    category = MagicMock(spec=discord.CategoryChannel)
    channels = {c.id: c for c in (general, members_only, staff_room)}
    guild.channels = [category, general, members_only, staff_room]
    guild.get_channel.side_effect = channels.get
    return SimpleNamespace(
        guild=guild,
        everyone=everyone,
        member_role=member_role,
        staff=staff,
        general=general,
        members_only=members_only,
        staff_room=staff_room,
        category=category,
    )


@pytest.fixture
def lock_service(bot, clock, lock_guild) -> ModerationService:
    bot.settings_store = SimpleNamespace(
        get=lambda key: lock_guild.member_role.id if key == "roles.member" else None
    )
    return ModerationService(bot, clock)


def snapshot(*channels: FakeChannel) -> dict:
    return {(c.id, role.id): pair(ow) for c in channels for role, ow in c.overwrites.items()}


def test_lock_overwrite_keeps_other_permissions() -> None:
    current = discord.PermissionOverwrite(embed_links=False, view_channel=True, send_messages=True)
    locked = lock_overwrite(current)
    assert locked.embed_links is False and locked.view_channel is True
    assert all(getattr(locked, name) is False for name in LOCK_PERMISSIONS)
    assert current.send_messages is True  # original untouched


def test_missing_lock_permissions() -> None:
    assert "manage_roles" in missing_lock_permissions(discord.Permissions(manage_channels=True))
    full = discord.Permissions(
        manage_roles=True, manage_channels=True, **dict.fromkeys(LOCK_PERMISSIONS, True)
    )
    assert missing_lock_permissions(full) == []


async def test_lockdown_and_exact_restore(lock_service, lock_guild, mod) -> None:
    g = lock_guild
    channels = (g.general, g.members_only, g.staff_room)
    before = snapshot(*channels)

    result = await lock_service.lockdown(g.guild, reason="raid", actor=mod)
    assert {c.id for c in result.changed} == {1, 2}
    assert result.failed == []
    assert await lock_service.lockdown_active(GUILD_ID)

    # Public channel: @everyone and the member role are locked; other bits are kept.
    general_everyone = g.general.overwrites[g.everyone]
    assert general_everyone.send_messages is False and general_everyone.embed_links is False
    assert g.general.overwrites[g.member_role].send_messages is False
    # Members-only channel: @everyone cannot see it, so only the member role is locked.
    assert g.members_only.overwrites[g.everyone].send_messages is None
    assert g.members_only.overwrites[g.member_role].send_messages is False
    # Staff channel and categories are untouched.
    g.staff_room.set_permissions.assert_not_awaited()

    restored = await lock_service.unlockdown(g.guild, reason="over", actor=mod)
    assert restored.restored == 3 and restored.failed == 0
    assert snapshot(*channels) == before
    # The member role had no overwrite in #general before; it is removed again.
    assert g.member_role not in g.general.overwrites
    assert not await lock_service.lockdown_active(GUILD_ID)


async def test_lockdown_twice_is_refused(lock_service, lock_guild) -> None:
    await lock_service.lockdown(lock_guild.guild, reason="raid")
    with pytest.raises(UserFacingError, match="already active"):
        await lock_service.lockdown(lock_guild.guild, reason="raid")


async def test_unlockdown_without_lockdown(lock_service, lock_guild) -> None:
    with pytest.raises(UserFacingError, match="No server lockdown"):
        await lock_service.unlockdown(lock_guild.guild, reason="x")


async def test_lockdown_needs_bot_permissions(lock_service, lock_guild) -> None:
    lock_guild.guild.me.guild_permissions = discord.Permissions(manage_channels=True)
    with pytest.raises(UserFacingError, match="Manage Roles"):
        await lock_service.lockdown(lock_guild.guild, reason="raid")
    assert await count_rows(lock_service.db, SavedOverwrite) == 0


async def test_lockdown_partial_failure(lock_service, lock_guild) -> None:
    g = lock_guild
    g.members_only.fail = True
    result = await lock_service.lockdown(g.guild, reason="raid")
    assert [c.id for c in result.changed] == [1]
    assert [c.id for c in result.failed] == [2]
    # Only the changes that happened are saved for restoring.
    async with lock_service.db() as session:
        saved = list(await session.scalars(select(SavedOverwrite)))
    assert {row.channel_id for row in saved} == {1}


async def test_unlockdown_retries_failed_restores(lock_service, lock_guild) -> None:
    g = lock_guild
    before = snapshot(g.general, g.members_only)
    await lock_service.lockdown(g.guild, reason="raid")
    g.members_only.fail = True
    first = await lock_service.unlockdown(g.guild, reason="over")
    assert first.restored == 2 and first.failed == 1
    assert await lock_service.lockdown_active(GUILD_ID)

    g.members_only.fail = False
    second = await lock_service.unlockdown(g.guild, reason="over")
    assert second.restored == 1 and second.failed == 0
    assert snapshot(g.general, g.members_only) == before


async def test_unlockdown_skips_deleted_channels(lock_service, lock_guild) -> None:
    g = lock_guild
    await lock_service.lockdown(g.guild, reason="raid")
    g.guild.get_channel.side_effect = {1: g.general}.get  # channel 2 was deleted
    result = await lock_service.unlockdown(g.guild, reason="over")
    assert result.gone == 1 and result.restored == 2
    assert not await lock_service.lockdown_active(GUILD_ID)


async def test_lock_and_unlock_channel(lock_service, lock_guild, mod) -> None:
    g = lock_guild
    before = snapshot(g.general)
    await lock_service.lock_channel(g.general, mod, "heated")
    assert g.general.overwrites[g.everyone].send_messages is False
    with pytest.raises(UserFacingError, match="already locked"):
        await lock_service.lock_channel(g.general, mod, "again")
    await lock_service.unlock_channel(g.general, mod, "calm")
    assert snapshot(g.general) == before
    with pytest.raises(UserFacingError, match="not locked"):
        await lock_service.unlock_channel(g.general, mod, "calm")


async def test_channel_lock_and_lockdown_do_not_mix(lock_service, lock_guild, mod) -> None:
    g = lock_guild
    original = snapshot(g.general, g.members_only)
    await lock_service.lock_channel(g.general, mod, "heated")
    locked = snapshot(g.general)
    await lock_service.lockdown(g.guild, reason="raid", actor=mod)
    with pytest.raises(UserFacingError, match="server lockdown"):
        await lock_service.unlock_channel(g.general, mod, "x")
    with pytest.raises(UserFacingError, match="server lockdown"):
        await lock_service.lock_channel(g.members_only, mod, "x")

    await lock_service.unlockdown(g.guild, reason="over", actor=mod)
    assert snapshot(g.general) == locked  # still locked with /lock
    await lock_service.unlock_channel(g.general, mod, "calm")
    assert snapshot(g.general, g.members_only) == original


# --- purge -------------------------------------------------------------------------------


def message(*, author_id=1, bot=False, content="", attachments=(), pinned=False):
    return SimpleNamespace(
        author=SimpleNamespace(id=author_id, bot=bot),
        content=content,
        attachments=list(attachments),
        pinned=pinned,
    )


def test_purge_filter() -> None:
    plain = message(content="hello")
    link = message(content="see https://example.com")
    invite = message(content="join discord.gg/abc")
    bot_msg = message(author_id=2, bot=True, content="beep")
    file_msg = message(attachments=[object()])
    pinned = message(content="rules", pinned=True)

    assert PurgeFilter().matches(plain) and not PurgeFilter().matches(pinned)
    assert not PurgeFilter().active and PurgeFilter(bots=True).active
    assert PurgeFilter(user_id=2).matches(bot_msg) and not PurgeFilter(user_id=2).matches(plain)
    assert PurgeFilter(bots=True).matches(bot_msg) and not PurgeFilter(bots=True).matches(plain)
    links = PurgeFilter(links=True)
    assert links.matches(link) and links.matches(invite) and not links.matches(plain)
    files = PurgeFilter(attachments=True)
    assert files.matches(file_msg) and not files.matches(plain)
    combined = PurgeFilter(user_id=1, links=True)
    assert combined.matches(link) and not combined.matches(plain)
    assert combined.describe() == "author <@1>, links"


@pytest.mark.parametrize(
    ("channel_id", "parent_id", "allowed"),
    [(800, None, False), (801, None, False), (802, 800, False), (802, 1, True), (802, None, True)],
)
async def test_purge_keeps_the_audit_trail(bot, guild, mod, channel_id, parent_id, allowed) -> None:
    bot.settings_store = SimpleNamespace(get={"channels.mod_log": 800, "channels.alerts": 801}.get)
    cog = Moderation(bot)
    channel = MagicMock(spec=discord.TextChannel if parent_id is None else discord.Thread)
    channel.id, channel.parent_id = channel_id, parent_id
    channel.purge = AsyncMock(return_value=[])
    interaction = MagicMock(guild=guild, user=mod, channel=channel)
    interaction.response.defer = interaction.followup.send = AsyncMock()
    if allowed:
        await cog.purge.callback(cog, interaction, 10)
        channel.purge.assert_awaited_once()
    else:
        with pytest.raises(UserFacingError, match="log channels"):
            await cog.purge.callback(cog, interaction, 10)
        channel.purge.assert_not_awaited()


@pytest.mark.parametrize("name", ["slowmode", "lock", "unlock"])
async def test_channel_commands_need_a_visible_channel(bot, guild, mod, name) -> None:
    cog = Moderation(bot)
    channel = MagicMock(spec=discord.TextChannel)
    channel.permissions_for.return_value = discord.Permissions.none()
    channel.edit = AsyncMock()
    interaction = MagicMock(guild=guild, user=mod)
    interaction.response.defer = AsyncMock()
    with pytest.raises(UserFacingError, match="cannot see"):
        await getattr(cog, name).callback(cog, interaction, 5, channel=channel)
    channel.edit.assert_not_awaited()
    channel.permissions_for.assert_called_with(mod)


# --- cards -------------------------------------------------------------------------------


def card_text(view: discord.ui.LayoutView) -> str:
    return "\n".join(
        item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)
    )


def buttons(view: discord.ui.LayoutView) -> dict[str, discord.ui.Button]:
    return {i.label: i for i in view.walk_children() if isinstance(i, discord.ui.Button)}


def click(user, guild, *, client=None) -> MagicMock:
    interaction = MagicMock(user=user, guild=guild, guild_id=GUILD_ID)
    if client is not None:
        interaction.client = client
    interaction.response.is_done.return_value = False
    for name in ("send_message", "edit_message", "send_modal", "defer"):
        setattr(interaction.response, name, AsyncMock())
    interaction.edit_original_response = AsyncMock()
    return interaction


SUBJECT = Subject(20, "troublemaker", "https://cdn.discordapp.com/a.png")


async def test_command_replies_with_a_result_card(bot, guild, mod, target) -> None:
    target.display_avatar.url = "https://cdn.discordapp.com/a.png"
    interaction = click(mod, guild)
    interaction.response.is_done.return_value = True
    interaction.followup.send = AsyncMock()
    cog = Moderation(bot)
    await cog.kick.callback(cog, interaction, target, "spam in #general")
    kwargs = interaction.followup.send.await_args.kwargs
    text = card_text(kwargs["view"])
    assert "Member kicked" in text and "<@20>" in text and "spam in" in text and "Case #1" in text
    assert list(buttons(kwargs["view"])) == ["Edit reason", "History"]
    assert kwargs["ephemeral"] is True
    assert kwargs["allowed_mentions"] is NO_MENTIONS


async def test_result_card_shows_the_escalation(service, guild, mod, target) -> None:
    target.display_avatar.url = "https://cdn.discordapp.com/a.png"
    for _ in range(3):
        result = await service.warn(guild, mod, target, "spam")
    text = card_text(result_view(service, result, target))
    assert "Member warned" in text and "timeout applied (case #4)" in text


async def test_longest_note_fits_in_a_card(service, guild, mod, target) -> None:
    await service.note(guild, mod, target, "@" * 1000)
    case = await service.get_case(1)
    view = CaseView(service, case, SUBJECT)
    assert view.content_length() <= 4000
    assert card_text(view).count("@\u200b") == 1000
    assert "Edit note" in buttons(view)


async def test_case_view_of_a_user_who_left(bot, service, guild, mod, target) -> None:
    await service.ban(guild, mod, target, "**bold** <@&5>", duration=timedelta(days=7))
    bot.get_user = lambda user_id: None
    interaction = click(mod, guild)
    cog = Moderation(bot)
    await cog.case_view.callback(cog, interaction, 1)
    view = interaction.response.send_message.await_args.kwargs["view"]
    text = card_text(view)
    assert "Ban" in text and "7d" in text and "DM delivered" in text
    assert "<@&5>" not in text and "**bold**" not in text
    assert not [i for i in view.walk_children() if isinstance(i, discord.ui.Thumbnail)]


async def test_history_pages(service, guild, mod, target) -> None:
    for number in range(1, 22):
        await service.note(guild, mod, target, f"note {number}")
    view = HistoryView(service, SUBJECT, await service.history_page(target.id))
    assert "note 21" in card_text(view) and "note 11" not in card_text(view)
    assert "Page 1 of 3" in card_text(view) and "Note: 21" in card_text(view)
    assert buttons(view)["Newer"].disabled and not buttons(view)["Older"].disabled

    interaction = click(mod, guild)
    await buttons(view)["Older"].callback(interaction)
    kwargs = interaction.response.edit_message.await_args.kwargs
    assert "note 11" in card_text(kwargs["view"]) and "Page 2 of 3" in card_text(kwargs["view"])
    assert kwargs["allowed_mentions"] is NO_MENTIONS

    last = HistoryView(service, SUBJECT, await service.history_page(target.id, 99))
    assert last.page.number == 3 and buttons(last)["Older"].disabled


async def test_longest_history_page_fits_in_a_card(service, guild, mod, target) -> None:
    for _ in range(11):
        await service.note(guild, mod, target, "@" * 1000)
    subject = Subject(20, "_" * 100, SUBJECT.avatar_url)
    view = HistoryView(service, subject, await service.history_page(target.id))
    assert view.content_length() <= 4000
    assert card_text(view).count("📝") == 10


async def test_empty_history_has_no_buttons(service) -> None:
    view = HistoryView(service, SUBJECT, await service.history_page(20))
    assert "No cases." in card_text(view) and not buttons(view)


async def test_history_button(service, guild, mod, target) -> None:
    result = await service.warn(guild, mod, target, "spam")
    interaction = click(mod, guild)
    await buttons(CaseView(service, result.case, SUBJECT))["History"].callback(interaction)
    kwargs = interaction.response.send_message.await_args.kwargs
    assert "Moderation history" in card_text(kwargs["view"]) and kwargs["ephemeral"] is True


async def test_edit_reason_button_updates_the_card(service, guild, mod, target) -> None:
    result = await service.warn(guild, mod, target, "old reason")
    await service.edit_reason(guild, mod, 1, "edited meanwhile")
    view = CaseView(service, result.case, SUBJECT, title="Member warned")
    interaction = click(mod, guild)
    await buttons(view)["Edit reason"].callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert modal.reason.default == "edited meanwhile"

    modal.reason._value = "new reason"
    submit = click(mod, guild)
    await modal.on_submit(submit)
    assert (await service.get_case(1)).reason == "new reason"
    text = card_text(submit.edit_original_response.await_args.kwargs["view"])
    assert "new reason" in text and "Member warned" in text and "Edited by <@10>" in text


async def test_edit_reason_button_keeps_the_hierarchy(service, guild, mod) -> None:
    owner = make_member(OWNER_ID, 100, guild)
    guild.get_member.return_value = mod
    result = await service.warn(guild, owner, mod, "about the moderator")
    modal = ReasonModal(CaseView(service, result.case, SUBJECT), result.case)
    modal.reason._value = "nothing happened"
    with pytest.raises(UserFacingError, match="yourself"):
        await modal.on_submit(click(mod, guild))
    assert (await service.get_case(1)).reason == "about the moderator"


async def test_buttons_and_form_check_the_staff_level(bot, service, guild, mod, target) -> None:
    bot.cooldowns = SimpleNamespace(buttons=SimpleNamespace(hit=lambda user_id: 0))
    result = await service.warn(guild, mod, target, "spam")
    case_view = CaseView(service, result.case, SUBJECT)
    history = HistoryView(service, SUBJECT, await service.history_page(20))
    for source in (case_view, history, ReasonModal(case_view, result.case)):
        mod.roles = [SimpleNamespace(id=MOD_ROLE)]
        assert await source.interaction_check(click(mod, guild, client=bot))
        mod.roles = []
        with pytest.raises(MissingStaffLevelError):
            await source.interaction_check(click(mod, guild, client=bot))


# --- service access ----------------------------------------------------------------------


def test_get_moderation(bot) -> None:
    from bot.cogs.moderation import get_moderation

    cog = Moderation(bot)
    bot.get_cog = lambda name: cog if name == "Moderation" else None
    assert get_moderation(bot) is cog.service
    bot.modules = SimpleNamespace(is_enabled_for=lambda obj: False)
    assert get_moderation(bot) is None
    bot.get_cog = lambda name: None
    assert get_moderation(bot) is None


def test_action_values_fit_column() -> None:
    assert all(len(action.value) <= 20 for action in Action)
