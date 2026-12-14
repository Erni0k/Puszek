from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from bot.cogs.onboarding.cog import ACCEPT_CUSTOM_ID, Onboarding, RulesView, SurveyModal
from bot.cogs.onboarding.logic import (
    parse_answer,
    quarantine_end,
    render_welcome,
    survey_changes,
)
from bot.cogs.onboarding.models import OnboardingMember
from bot.config import BotConfig, OnboardingConfig, SurveyQuestion
from bot.core.errors import UserFacingError
from bot.core.settings import SPECS, SettingError, parse_value
from bot.db.base import Base, create_engine, create_session_factory

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
GUILD_ID = 42
OWNER_ID = 1
BOT_ID = 99
WELCOME_CHANNEL = 300000000000000001
RULES_CHANNEL = 300000000000000002
MOD_ROLE = 100000000000000500
MEMBER_ROLE = 100000000000000700
NEWCOMER_ROLE = 100000000000000800
CS = 200000000000000001
MATH = 200000000000000002
YEAR1 = 200000000000000011
YEAR2 = 200000000000000012


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def question(label: str, *roles: int, required: bool = True) -> dict:
    return {
        "label": label,
        "required": required,
        "options": [{"label": f"o{r}", "role": r} for r in roles],
    }


# --- pure logic --------------------------------------------------------------------------


def test_render_welcome_placeholders() -> None:
    text = render_welcome(
        "Hi {member} ({name}) on {server}! Read {rules}.",
        member_mention="<@5>",
        name="*bold* @everyone",
        server="Club",
        rules_channel_id=RULES_CHANNEL,
    )
    assert text.startswith("Hi <@5> (")
    assert "@everyone" not in text and r"\*bold\*" in text
    assert f"<#{RULES_CHANNEL}>" in text


def test_render_welcome_does_not_format_attributes() -> None:
    template = "{member.guild} {0} {member!r} {name.__class__} {member}"
    text = render_welcome(
        template, member_mention="<@5>", name="n", server="s", rules_channel_id=None
    )
    assert text == "{member.guild} {0} {member!r} {name.__class__} <@5>"


def test_quarantine_end() -> None:
    young = NOW - timedelta(days=2)
    assert quarantine_end(young, NOW, 7) == young + timedelta(days=7)
    assert quarantine_end(NOW - timedelta(days=8), NOW, 7) is None
    assert quarantine_end(young, NOW, 0) is None
    # SQLite gives naive datetimes back
    assert quarantine_end(young.replace(tzinfo=None), NOW, 7) == young + timedelta(days=7)


def test_parse_answer() -> None:
    required = SurveyQuestion.model_validate(question("Year", YEAR1, YEAR2))
    optional = SurveyQuestion.model_validate(question("Year", YEAR1, required=False))
    assert parse_answer(["1"], required) == 1
    assert parse_answer([], optional) is None
    for bad in ([], ["2"], ["-1"], ["x"], [str(YEAR1)], ["0", "1"], ["0 "]):
        with pytest.raises(UserFacingError):
            parse_answer(bad, required)


def test_survey_changes() -> None:
    questions = [
        SurveyQuestion.model_validate(question("Major", CS, MATH)),
        SurveyQuestion.model_validate(question("Year", YEAR1, YEAR2, required=False)),
    ]
    assert survey_changes(questions, [0, 1], []) == ([CS, YEAR2], [])
    assert survey_changes(questions, [1, None], [CS, YEAR1]) == ([MATH], [CS])
    assert survey_changes(questions, [0, None], [CS]) == ([], [])
    with pytest.raises(UserFacingError):
        survey_changes(questions, [0], [])


# --- config ------------------------------------------------------------------------------


def test_onboarding_config_defaults() -> None:
    config = BotConfig()
    assert config.onboarding.quarantine_days == 7
    assert config.onboarding.survey == []
    assert config.roles.newcomer is None


def test_survey_config_validation() -> None:
    with pytest.raises(ValidationError):
        SurveyQuestion.model_validate(question("Major", CS, CS))
    with pytest.raises(ValidationError):
        SurveyQuestion.model_validate(question("x" * 46, CS))
    with pytest.raises(ValidationError):
        SurveyQuestion.model_validate({"label": "Empty", "options": []})
    with pytest.raises(ValidationError):
        OnboardingConfig.model_validate({"survey": [question(f"q{i}", CS) for i in range(6)]})
    with pytest.raises(ValidationError):
        OnboardingConfig.model_validate({"quarantine_days": -1})


def test_runtime_settings() -> None:
    assert parse_value(SPECS["onboarding.quarantine_days"], "0") == 0
    with pytest.raises(SettingError):
        parse_value(SPECS["onboarding.quarantine_days"], "400")
    assert parse_value(SPECS["roles.newcomer"], f"<@&{NEWCOMER_ROLE}>") == NEWCOMER_ROLE


# --- cog ---------------------------------------------------------------------------------


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


def make_role(role_id: int, position: int = 10, **perms: bool) -> MagicMock:
    role = MagicMock(spec=discord.Role)
    role.id = role_id
    role.position = position
    role.managed = False
    role.is_default.return_value = False
    role.permissions = discord.Permissions(**perms)
    role.__ge__ = lambda self, other: position >= other
    return role


@pytest.fixture
def roles() -> dict[int, MagicMock]:
    return {r: make_role(r) for r in (MEMBER_ROLE, NEWCOMER_ROLE, CS, MATH, YEAR1, YEAR2, MOD_ROLE)}


@pytest.fixture
def welcome_channel() -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock()
    return channel


@pytest.fixture
def guild(roles, welcome_channel) -> MagicMock:
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD_ID
    guild.name = "Club"
    guild.owner_id = OWNER_ID
    guild.me = MagicMock(spec=discord.Member)
    guild.me.top_role = 50
    guild.me.guild_permissions = discord.Permissions(manage_roles=True)
    guild.get_role.side_effect = roles.get
    guild.get_channel.side_effect = {WELCOME_CHANNEL: welcome_channel}.get
    guild.members = {}
    guild.get_member.side_effect = lambda user_id: guild.members.get(user_id)
    return guild


def make_member(guild, member_id: int, *, age_days: float, roles=()) -> MagicMock:
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.bot = False
    member.guild = guild
    member.mention = f"<@{member_id}>"
    member.display_name = f"user{member_id}"
    member.created_at = NOW - timedelta(days=age_days)
    member.roles = list(roles)
    member.top_role = 1

    async def add_roles(*added, reason=None):
        member.roles.extend(added)

    async def remove_roles(*removed, reason=None):
        member.roles[:] = [r for r in member.roles if r not in removed]

    member.add_roles = AsyncMock(side_effect=add_roles)
    member.remove_roles = AsyncMock(side_effect=remove_roles)
    guild.members[member_id] = member
    return member


@pytest.fixture
def settings() -> dict:
    return {
        "channels.welcome": WELCOME_CHANNEL,
        "channels.rules": RULES_CHANNEL,
        "messages.welcome": "Welcome {member}! See {rules}.",
        "roles.member": MEMBER_ROLE,
        "roles.newcomer": NEWCOMER_ROLE,
        "onboarding.quarantine_days": 7,
    }


def make_bot(db, settings, survey=None) -> SimpleNamespace:
    config = BotConfig.model_validate(
        {"roles": {"moderators": [MOD_ROLE]}, "onboarding": {"survey": survey or []}}
    )
    return SimpleNamespace(
        db=db,
        config=config,
        home_guild_id=GUILD_ID,
        settings_store=SimpleNamespace(get=settings.get),
        modules=SimpleNamespace(is_enabled_for=lambda obj: True),
        modlog=SimpleNamespace(send=AsyncMock()),
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def bot(db, settings) -> SimpleNamespace:
    return make_bot(db, settings)


@pytest.fixture
def cog(bot, clock) -> Onboarding:
    return Onboarding(bot, clock)  # type: ignore[arg-type]


def make_interaction(guild, member) -> MagicMock:
    interaction = MagicMock()
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.user = member
    interaction.response.send_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


async def get_record(db, user_id: int) -> OnboardingMember | None:
    async with db() as session:
        return await session.scalar(
            select(OnboardingMember).where(OnboardingMember.user_id == user_id)
        )


async def test_join_sends_welcome_only_pinging_member(cog, guild, welcome_channel) -> None:
    member = make_member(guild, 20, age_days=100)
    await cog.on_member_join(member)
    welcome_channel.send.assert_awaited_once()
    text = welcome_channel.send.await_args.args[0]
    assert text == f"Welcome <@20>! See <#{RULES_CHANNEL}>."
    mentions = welcome_channel.send.await_args.kwargs["allowed_mentions"]
    assert mentions.everyone is False and mentions.roles is False
    assert mentions.users == [member]
    member.add_roles.assert_not_awaited()  # old account: no quarantine
    assert await get_record(cog.bot.db, 20) is None


async def test_join_quarantines_new_account(cog, bot, guild, roles) -> None:
    member = make_member(guild, 20, age_days=2)
    await cog.on_member_join(member)
    assert roles[NEWCOMER_ROLE] in member.roles
    record = await get_record(bot.db, 20)
    assert record is not None and record.quarantined_until is not None
    bot.modlog.send.assert_awaited_once()
    assert bot.modlog.send.await_args.kwargs["title"] == "New account quarantined"


async def test_join_ignored_when_module_disabled(cog, bot, guild, welcome_channel) -> None:
    bot.modules.is_enabled_for = lambda obj: False
    await cog.on_member_join(make_member(guild, 20, age_days=2))
    welcome_channel.send.assert_not_awaited()


async def test_quarantine_off_without_newcomer_role(cog, settings, guild) -> None:
    settings["roles.newcomer"] = None
    member = make_member(guild, 20, age_days=1)
    await cog.on_member_join(member)
    member.add_roles.assert_not_awaited()


async def test_accept_gives_member_role(cog, bot, guild, roles) -> None:
    member = make_member(guild, 20, age_days=100)
    interaction = make_interaction(guild, member)
    await cog.accept(interaction)
    assert roles[MEMBER_ROLE] in member.roles
    interaction.response.send_message.assert_awaited_once()
    interaction.response.send_modal.assert_not_awaited()
    record = await get_record(bot.db, 20)
    assert record is not None and record.accepted_at is not None


async def test_accept_opens_survey(db, settings, clock, guild) -> None:
    bot = make_bot(db, settings, survey=[question("Major", CS, MATH)])
    cog = Onboarding(bot, clock)  # type: ignore[arg-type]
    interaction = make_interaction(guild, make_member(guild, 20, age_days=100))
    await cog.accept(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert isinstance(modal, SurveyModal)
    assert [o.value for o in modal.selects[0].options] == ["0", "1"]


async def test_accept_without_member_role(cog, settings, guild) -> None:
    settings["roles.member"] = None
    with pytest.raises(UserFacingError, match="not set up"):
        await cog.accept(make_interaction(guild, make_member(guild, 20, age_days=100)))


async def test_accept_refuses_dangerous_member_role(cog, guild, roles) -> None:
    roles[MEMBER_ROLE].permissions = discord.Permissions(administrator=True)
    member = make_member(guild, 20, age_days=100)
    with pytest.raises(UserFacingError):
        await cog.accept(make_interaction(guild, member))
    member.add_roles.assert_not_awaited()


async def test_accept_refuses_staff_role_as_member_role(cog, settings, guild) -> None:
    settings["roles.member"] = MOD_ROLE  # no Discord permissions, but it is a staff level
    member = make_member(guild, 20, age_days=100)
    with pytest.raises(UserFacingError):
        await cog.accept(make_interaction(guild, member))
    member.add_roles.assert_not_awaited()


async def test_quarantined_member_gets_access_after_release(cog, bot, clock, guild, roles) -> None:
    member = make_member(guild, 20, age_days=2)
    await cog.on_member_join(member)
    interaction = make_interaction(guild, member)
    await cog.accept(interaction)
    assert roles[MEMBER_ROLE] not in member.roles
    assert (
        "Your account is new"
        in interaction.response.send_message.await_args.kwargs["embed"].description
    )

    clock.now = NOW + timedelta(days=4)
    assert await cog.release_expired(guild) == 0
    clock.now = NOW + timedelta(days=5, minutes=1)
    assert await cog.release_expired(guild) == 1
    assert roles[MEMBER_ROLE] in member.roles
    assert roles[NEWCOMER_ROLE] not in member.roles
    record = await get_record(bot.db, 20)
    assert record is not None and record.quarantined_until is None


async def test_release_without_acceptance_gives_no_member_role(cog, guild, roles) -> None:
    member = make_member(guild, 20, age_days=2)
    await cog.on_member_join(member)
    moderator = make_member(guild, 10, age_days=500)
    interaction = make_interaction(guild, moderator)
    with pytest.raises(UserFacingError, match="highest role"):
        await cog.release_command.callback(cog, interaction, member)
    moderator.top_role = 20
    await cog.release_command.callback(cog, interaction, member)
    assert roles[NEWCOMER_ROLE] not in member.roles
    assert roles[MEMBER_ROLE] not in member.roles
    with pytest.raises(UserFacingError, match="not quarantined"):
        await cog.release_command.callback(cog, interaction, member)

    # Accepting after an early release gives full access instead of a new quarantine.
    await cog.accept(make_interaction(guild, member))
    assert roles[MEMBER_ROLE] in member.roles
    assert roles[NEWCOMER_ROLE] not in member.roles


async def test_accept_quarantines_member_who_joined_earlier(cog, guild, roles) -> None:
    member = make_member(guild, 20, age_days=1)
    await cog.accept(make_interaction(guild, member))
    assert roles[NEWCOMER_ROLE] in member.roles
    assert roles[MEMBER_ROLE] not in member.roles


async def test_survey_assigns_roles(db, settings, clock, guild, roles) -> None:
    survey = [question("Major", CS, MATH), question("Year", YEAR1, YEAR2, required=False)]
    bot = make_bot(db, settings, survey=survey)
    cog = Onboarding(bot, clock)  # type: ignore[arg-type]
    member = make_member(guild, 20, age_days=100, roles=[roles[MATH]])
    questions = list(bot.config.onboarding.survey)
    await cog.apply_survey(make_interaction(guild, member), questions, [["0"], []])
    assert roles[CS] in member.roles and roles[MATH] not in member.roles
    record = await get_record(db, 20)
    assert record is not None and record.survey_at is not None


async def test_survey_rejects_forged_answers(db, settings, clock, guild) -> None:
    bot = make_bot(db, settings, survey=[question("Major", CS, MATH)])
    cog = Onboarding(bot, clock)  # type: ignore[arg-type]
    member = make_member(guild, 20, age_days=100)
    questions = list(bot.config.onboarding.survey)
    for forged in (["5"], [str(MOD_ROLE)], ["0", "1"]):
        with pytest.raises(UserFacingError):
            await cog.apply_survey(make_interaction(guild, member), questions, [forged])
    member.add_roles.assert_not_awaited()


async def test_survey_skips_reserved_and_dangerous_roles(db, settings, clock, guild, roles) -> None:
    survey = [question("Major", MOD_ROLE, CS), question("Year", YEAR1, YEAR2)]
    roles[YEAR1].permissions = discord.Permissions(kick_members=True)
    bot = make_bot(db, settings, survey=survey)
    cog = Onboarding(bot, clock)  # type: ignore[arg-type]
    member = make_member(guild, 20, age_days=100)
    interaction = make_interaction(guild, member)
    await cog.apply_survey(interaction, list(bot.config.onboarding.survey), [["0"], ["0"]])
    assert member.roles == []
    description = interaction.response.send_message.await_args.kwargs["embed"].description
    assert "could not be assigned" in description


async def test_survey_rejects_changed_config(db, settings, clock, guild) -> None:
    bot = make_bot(db, settings, survey=[question("Major", CS, MATH)])
    cog = Onboarding(bot, clock)  # type: ignore[arg-type]
    stale = [SurveyQuestion.model_validate(question("Old", CS))]
    with pytest.raises(UserFacingError, match="changed"):
        await cog.apply_survey(
            make_interaction(guild, make_member(guild, 20, age_days=100)), stale, [["0"]]
        )


async def test_rules_view_is_persistent(cog) -> None:
    view = RulesView(cog, "Akceptuję")
    assert view.timeout is None and view.is_persistent()
    (button,) = view.children
    assert button.custom_id == ACCEPT_CUSTOM_ID and button.label == "Akceptuję"


def test_commented_survey_example_is_valid() -> None:
    import yaml

    path = Path(__file__).resolve().parents[2] / "config.example.yaml"
    lines = path.read_text(encoding="utf-8").splitlines()
    start = lines.index("  # survey:")
    block = []
    for line in lines[start:]:
        if not line.startswith("  #"):
            break
        block.append(line[4:])
    data = yaml.safe_load("\n".join(block))
    config = OnboardingConfig.model_validate(data)
    assert [q.label for q in config.survey] == [
        "Field of study",
        "Year of study",
        "Experience level",
    ]
