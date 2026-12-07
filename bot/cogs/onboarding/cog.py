"""Onboarding: welcome message, rules acceptance, the form after it and quarantine of
new accounts (replaces MEE6 and Carl-bot welcome messages)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import select

from bot.cogs.onboarding.logic import (
    as_utc,
    is_quarantined,
    parse_answer,
    quarantine_end,
    render_welcome,
    survey_changes,
)
from bot.cogs.onboarding.models import OnboardingMember
from bot.core.cooldowns import CooldownView
from bot.core.errors import (
    ModuleDisabledError,
    UserFacingError,
    handle_interaction_error,
    report_error,
)
from bot.core.modlog import LogChannel
from bot.core.modules import module_of
from bot.core.permissions import StaffLevel, bot_role_problem, require_staff, reserved_role_ids
from bot.utils.embeds import Colour, Trusted, make_embed, success_embed
from bot.utils.time import format_duration

if TYPE_CHECKING:
    from bot.config import SurveyQuestion
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

ACCEPT_CUSTOM_ID = "puszek:onboarding:accept"
RELEASE_INTERVAL_SECONDS = 300
POST_PERMISSIONS = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _context(interaction: discord.Interaction[Any]) -> tuple[discord.Guild, discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        raise UserFacingError("This can only be used on the server.")
    return interaction.guild, interaction.user


def timestamp(value: datetime) -> str:
    return f"<t:{int(as_utc(value).timestamp())}:R>"


class RulesView(CooldownView):
    """The persistent "I accept" button under the rules. Works after restarts because
    it is registered with a fixed custom ID and no timeout."""

    def __init__(self, cog: Onboarding, label: str = "I accept") -> None:
        super().__init__(timeout=None)
        self.cog = cog
        button: discord.ui.Button[RulesView] = discord.ui.Button(
            label=label, style=discord.ButtonStyle.success, custom_id=ACCEPT_CUSTOM_ID
        )
        button.callback = self.accept
        self.add_item(button)

    async def accept(self, interaction: discord.Interaction[Any]) -> None:
        await self.cog.accept(interaction)


class SurveyModal(discord.ui.Modal):
    """The form shown after accepting the rules: one select menu per question.

    Option values are indices into the configured options; the roles behind them are
    looked up in the config on submit, never taken from the client.
    """

    def __init__(self, cog: Onboarding, title: str, questions: list[SurveyQuestion]) -> None:
        super().__init__(title=title, timeout=600)
        self.cog = cog
        self.questions = questions
        self.selects: list[discord.ui.Select[Any]] = []
        for question in questions:
            select: discord.ui.Select[Any] = discord.ui.Select(
                options=[
                    discord.SelectOption(
                        label=option.label, value=str(index), description=option.description
                    )
                    for index, option in enumerate(question.options)
                ],
                min_values=1 if question.required else 0,
                max_values=1,
                required=question.required,
            )
            self.selects.append(select)
            self.add_item(
                discord.ui.Label(
                    text=question.label, description=question.description, component=select
                )
            )

    async def interaction_check(self, interaction: discord.Interaction[Any]) -> bool:
        if interaction.guild_id != self.cog.bot.home_guild_id:
            return False
        if not self.cog.bot.modules.is_enabled_for(self.cog):
            raise ModuleDisabledError(module_of(self.cog))
        return True

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        answers = [list(select.values) for select in self.selects]
        await self.cog.apply_survey(interaction, self.questions, answers)

    async def on_error(self, interaction: discord.Interaction[Any], error: Exception) -> None:
        await handle_interaction_error(interaction, error)


class Onboarding(commands.Cog):
    rules_group = app_commands.Group(
        name="rules",
        description="Server rules",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )
    onboarding_group = app_commands.Group(
        name="onboarding",
        description="Onboarding and quarantine",
        guild_only=True,
        default_permissions=discord.Permissions(moderate_members=True),
    )

    def __init__(self, bot: PuszekBot, clock: Clock = _utcnow) -> None:
        self.bot = bot
        self.clock = clock

    async def cog_load(self) -> None:
        self.bot.add_view(RulesView(self, self.bot.config.onboarding.accept_label))
        self.release_task.start()

    async def cog_unload(self) -> None:
        self.release_task.cancel()

    # --- helpers -------------------------------------------------------------------------

    @property
    def quarantine_days(self) -> int:
        return int(self.bot.settings_store.get("onboarding.quarantine_days"))

    def configured_role(self, guild: discord.Guild, key: str) -> discord.Role | None:
        """The role stored under ``key`` if it exists and the bot may hand it out."""
        role_id = self.bot.settings_store.get(key)
        if role_id is None:
            return None
        role = guild.get_role(int(role_id))
        if role is None:
            log.warning("Configured %s does not exist", key)
            return None
        problem = bot_role_problem(role, guild.me)
        if problem:
            log.warning("Configured %s cannot be assigned: %s", key, problem)
            return None
        return role

    async def get_record(self, session: Any, guild_id: int, user_id: int) -> OnboardingMember:
        record = await session.scalar(
            select(OnboardingMember).where(
                OnboardingMember.guild_id == guild_id, OnboardingMember.user_id == user_id
            )
        )
        if record is None:
            record = OnboardingMember(guild_id=guild_id, user_id=user_id)
            session.add(record)
        return record

    async def quarantine(self, member: discord.Member) -> datetime | None:
        """Give a too-new account the newcomer role. Returns the end of the quarantine,
        or ``None`` if the account is old enough or quarantine is not set up."""
        now = self.clock()
        until = quarantine_end(member.created_at, now, self.quarantine_days)
        if until is None:
            return None
        newcomer = self.configured_role(member.guild, "roles.newcomer")
        if newcomer is None:
            return None
        async with self.bot.db() as session, session.begin():
            record = await self.get_record(session, member.guild.id, member.id)
            if record.released_at is not None:
                # Released before (e.g. early by staff): do not quarantine again.
                return None
            already = is_quarantined(record.quarantined_until, now)
            record.quarantined_until = until
        if newcomer not in member.roles:
            await member.add_roles(newcomer, reason="Onboarding: new account quarantine")
        if not already:
            age = format_duration(now - as_utc(member.created_at))
            await self.bot.modlog.send(
                LogChannel.MEMBER,
                title="New account quarantined",
                colour=Colour.WARNING,
                user=member,
                fields=[
                    ("Member", Trusted(member.mention), True),
                    ("Account age", age, True),
                    ("Until", Trusted(timestamp(until)), True),
                ],
            )
        return until

    async def release(
        self, guild: discord.Guild, user_id: int, *, actor: discord.Member | None = None
    ) -> bool:
        """End a quarantine: remove the newcomer role and give the member role if the
        rules were accepted. Returns False if the user was not quarantined."""
        async with self.bot.db() as session, session.begin():
            record = await session.scalar(
                select(OnboardingMember).where(
                    OnboardingMember.guild_id == guild.id, OnboardingMember.user_id == user_id
                )
            )
            if record is None or record.quarantined_until is None:
                return False
            record.quarantined_until = None
            record.released_at = self.clock()
            accepted = record.accepted_at is not None
        member = guild.get_member(user_id)
        if member is None:
            return True
        reason = "Onboarding: quarantine ended"
        newcomer = self.configured_role(guild, "roles.newcomer")
        if newcomer is not None and newcomer in member.roles:
            await member.remove_roles(newcomer, reason=reason)
        member_role = self.configured_role(guild, "roles.member")
        if accepted and member_role is not None and member_role not in member.roles:
            await member.add_roles(member_role, reason=reason)
        fields: list[tuple[object, object, bool]] = [("Member", Trusted(member.mention), True)]
        if actor is not None:
            fields.append(("Released by", Trusted(actor.mention), True))
        await self.bot.modlog.send(
            LogChannel.MEMBER, title="Quarantine ended", user=member, fields=fields
        )
        return True

    # --- events --------------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not self.bot.modules.is_enabled_for(self):
            return
        if member.guild.id != self.bot.home_guild_id or member.bot:
            return
        await self.send_welcome(member)
        await self.quarantine(member)

    async def send_welcome(self, member: discord.Member) -> None:
        channel_id = self.bot.settings_store.get("channels.welcome")
        if channel_id is None:
            return
        channel = member.guild.get_channel(int(channel_id))
        if not isinstance(channel, discord.TextChannel):
            return
        text = render_welcome(
            self.bot.settings_store.get("messages.welcome"),
            member_mention=member.mention,
            name=member.display_name,
            server=member.guild.name,
            rules_channel_id=self.bot.settings_store.get("channels.rules"),
        )
        try:
            # Only the new member may be pinged, whatever the template contains.
            await channel.send(
                text[:2000],
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, roles=False, users=[member]
                ),
            )
        except discord.HTTPException as exc:
            log.info("Could not send the welcome message: HTTP %s", exc.status)

    @tasks.loop(seconds=RELEASE_INTERVAL_SECONDS)
    async def release_task(self) -> None:
        if not self.bot.modules.is_enabled_for(self):
            return
        guild = self.bot.get_guild(self.bot.home_guild_id)
        if guild is None:
            return
        try:
            await self.release_expired(guild)
        except Exception as exc:
            # Report and keep the loop running; an exception would stop it for good.
            await report_error(self.bot, exc, "onboarding release task")

    @release_task.before_loop
    async def before_release(self) -> None:
        await self.bot.wait_until_ready()

    async def release_expired(self, guild: discord.Guild) -> int:
        now = self.clock()
        async with self.bot.db() as session:
            user_ids = (
                await session.scalars(
                    select(OnboardingMember.user_id).where(
                        OnboardingMember.guild_id == guild.id,
                        OnboardingMember.quarantined_until.is_not(None),
                        OnboardingMember.quarantined_until <= now,
                    )
                )
            ).all()
        released = 0
        for user_id in user_ids:
            try:
                if await self.release(guild, user_id):
                    released += 1
            except discord.HTTPException as exc:
                log.warning("Could not release a quarantined member: HTTP %s", exc.status)
        return released

    # --- rules button and form -----------------------------------------------------------

    async def accept(self, interaction: discord.Interaction[Any]) -> None:
        guild, member = _context(interaction)
        member_role = self.configured_role(guild, "roles.member")
        if member_role is None:
            raise UserFacingError("Onboarding is not set up yet. Please contact the staff.")
        if not guild.me.guild_permissions.manage_roles:
            raise UserFacingError("The bot is missing the Manage Roles permission.")

        now = self.clock()
        async with self.bot.db() as session, session.begin():
            record = await self.get_record(session, guild.id, member.id)
            record.accepted_at = record.accepted_at or now
            until = record.quarantined_until
        if not is_quarantined(until, now):
            # Joined before the module was enabled, or the record was lost: check again.
            until = await self.quarantine(member)
        if until is not None and is_quarantined(until, now):
            await interaction.response.send_message(
                embed=make_embed(
                    "Rules accepted",
                    Trusted(
                        "Thanks! Your account is new, so you get full access "
                        f"{timestamp(until)}. Until then some channels are limited."
                    ),
                    colour=Colour.WARNING,
                ),
                ephemeral=True,
            )
            return

        if member_role not in member.roles:
            await member.add_roles(member_role, reason="Onboarding: rules accepted")
        questions = list(self.bot.config.onboarding.survey)
        if questions:
            await interaction.response.send_modal(
                SurveyModal(self, self.bot.config.onboarding.survey_title, questions)
            )
            return
        await interaction.response.send_message(
            embed=success_embed("Welcome!", "You accepted the rules and now have full access."),
            ephemeral=True,
        )

    async def apply_survey(
        self,
        interaction: discord.Interaction[Any],
        questions: list[SurveyQuestion],
        raw_answers: list[list[str]],
    ) -> None:
        guild, member = _context(interaction)
        # The config may have changed while the form was open.
        if list(self.bot.config.onboarding.survey) != questions:
            raise UserFacingError("The form changed. Please click the button again.")
        answers = [
            parse_answer(values, question)
            for values, question in zip(raw_answers, questions, strict=True)
        ]
        add_ids, remove_ids = survey_changes(questions, answers, (r.id for r in member.roles))

        reserved = reserved_role_ids(self.bot)
        skipped = 0

        def usable(role_id: int) -> discord.Role | None:
            nonlocal skipped
            role = guild.get_role(role_id)
            if role is None or role_id in reserved or bot_role_problem(role, guild.me):
                skipped += 1
                return None
            return role

        add = [r for r in map(usable, add_ids) if r is not None]
        remove = [r for r in map(usable, remove_ids) if r is not None]
        if add:
            await member.add_roles(*add, reason="Onboarding form")
        if remove:
            await member.remove_roles(*remove, reason="Onboarding form")
        async with self.bot.db() as session, session.begin():
            record = await self.get_record(session, guild.id, member.id)
            record.survey_at = self.clock()

        text = "Thanks! Your roles were updated."
        if skipped:
            log.warning("Skipped %d onboarding form roles that cannot be assigned", skipped)
            text += " Some roles could not be assigned; the staff will look into it."
        await interaction.response.send_message(
            embed=success_embed("Welcome!", text), ephemeral=True
        )

    # --- commands ------------------------------------------------------------------------

    @rules_group.command(name="post", description="Post the rules with the accept button")
    @app_commands.describe(channel="Channel (default: the rules channel, else this one)")
    @require_staff(StaffLevel.ADMIN)
    async def post_rules(
        self, interaction: discord.Interaction, channel: discord.TextChannel | None = None
    ) -> None:
        guild, _ = _context(interaction)
        target: object = channel
        if target is None:
            rules_id = self.bot.settings_store.get("channels.rules")
            target = guild.get_channel(int(rules_id)) if rules_id else interaction.channel
        if not isinstance(target, discord.TextChannel) or target.guild.id != guild.id:
            raise UserFacingError("Pick a text channel on this server.")
        if not target.permissions_for(guild.me).is_superset(POST_PERMISSIONS):
            raise UserFacingError(
                "The bot needs View Channel, Send Messages and Embed Links in that channel."
            )
        if self.configured_role(guild, "roles.member") is None:
            raise UserFacingError(
                "Set a member role the bot can assign first: /config set roles.member."
            )
        cfg = self.bot.config.onboarding
        embed = make_embed(cfg.rules_title, Trusted(cfg.rules_text), timestamp=False)
        message = await target.send(embed=embed, view=RulesView(self, cfg.accept_label))
        await interaction.response.send_message(
            embed=success_embed("Rules posted", Trusted(message.jump_url)), ephemeral=True
        )

    @onboarding_group.command(name="release", description="End a member's quarantine now")
    @app_commands.describe(member="Quarantined member")
    @require_staff(StaffLevel.MODERATOR)
    async def release_command(
        self, interaction: discord.Interaction, member: discord.Member
    ) -> None:
        guild, actor = _context(interaction)
        await interaction.response.defer(ephemeral=True)
        if not await self.release(guild, member.id, actor=actor):
            raise UserFacingError("That member is not quarantined.")
        await interaction.followup.send(
            embed=success_embed("Quarantine ended", Trusted(f"Released {member.mention}.")),
            ephemeral=True,
        )
