"""Panel routes for cases, logs, member search and statistics.

Cases are read here and only their reason can change; punishments are still given with
commands. Logs are limited to the log channels the person can see on Discord, so the panel
never shows more than the server does.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord
from aiohttp import web
from pydantic import BaseModel, ValidationError
from sqlalchemy import Integer, Select, cast, func, select

from bot.cogs.events.models import ClubEvent, EventAttendance, EventSignup, EventStatus
from bot.cogs.logging.models import LogEvent
from bot.cogs.moderation import get_moderation
from bot.cogs.moderation.models import ModCase
from bot.cogs.moderation.service import NOTE_LIMIT, REASON_LIMIT, Action
from bot.cogs.onboarding.models import OnboardingMember
from bot.cogs.panel.audit import record_change
from bot.cogs.panel.schemas_moderation import (
    MAX_MEMBER_RESULTS,
    CaseInfo,
    CasePage,
    CasesQuery,
    EventStats,
    LogEventInfo,
    LogPage,
    LogsQuery,
    MemberInfo,
    MembersQuery,
    MembersResponse,
    ReasonBody,
    StatsQuery,
    StatsResponse,
    WeekStats,
)
from bot.cogs.panel.server import PANEL, USER, PanelError, json_response, require_level
from bot.core.errors import UserFacingError
from bot.core.modlog import LogChannel
from bot.core.permissions import StaffLevel

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

JOIN_KIND, LEAVE_KIND = "member_join", "member_leave"
STORED_LOG_CHANNELS = (LogChannel.MESSAGE, LogChannel.MEMBER, LogChannel.SERVER, LogChannel.MOD)
HELD_EVENT_STATUSES = (EventStatus.ACTIVE, EventStatus.ENDED)
UNIX_EPOCH_JULIAN_DAY = 2440587.5


def parse[Q: BaseModel](model: type[Q], data: Mapping[str, Any]) -> Q:
    """``data`` validated as ``model``. The error names the fields, never the values."""
    try:
        return model.model_validate(dict(data))
    except ValidationError as error:
        # A check across fields (since before until) has no location.
        fields = sorted(
            {".".join(str(part) for part in e["loc"]) or "since, until" for e in error.errors()}
        )
        raise PanelError(400, f"Invalid value for: {', '.join(fields)}.") from None


def _id(value: int | None) -> str | None:
    return None if value is None else str(value)


def _home_guild(bot: PuszekBot) -> discord.Guild:
    guild = bot.get_guild(bot.home_guild_id)
    if guild is None:
        raise PanelError(503, "The bot is not connected to the server yet.")
    return guild


def _paged[S: Select[Any]](statement: S, page: int, page_size: int) -> S:
    return statement.limit(page_size).offset((page - 1) * page_size)


def _in_range(column: Any, since: datetime | None, until: datetime | None) -> list[Any]:
    conditions = []
    if since is not None:
        conditions.append(column >= since)
    if until is not None:
        conditions.append(column < until)
    return conditions


# --- cases -------------------------------------------------------------------------------


def case_info(case: ModCase, guild: discord.Guild) -> CaseInfo:
    moderator = guild.get_member(case.moderator_id)
    return CaseInfo(
        id=case.id,
        action=case.action,
        user_id=str(case.user_id),
        user_name=case.user_name,
        moderator_id=str(case.moderator_id),
        moderator_name=moderator.display_name if moderator is not None else None,
        reason=case.reason,
        duration_seconds=case.duration_seconds,
        dm_sent=case.dm_sent,
        automatic=case.automatic,
        created_at=case.created_at,
        edited_by=_id(case.edited_by),
        edited_at=case.edited_at,
    )


def case_filters(query: CasesQuery, guild_id: int) -> list[Any]:
    conditions = [ModCase.guild_id == guild_id]
    if query.user_id is not None:
        conditions.append(ModCase.user_id == query.user_id)
    if query.moderator_id is not None:
        conditions.append(ModCase.moderator_id == query.moderator_id)
    if query.action is not None:
        conditions.append(ModCase.action == query.action.value)
    conditions.extend(_in_range(ModCase.created_at, query.since, query.until))
    return conditions


@require_level(StaffLevel.MODERATOR)
async def list_cases(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    query = parse(CasesQuery, request.query)
    guild = _home_guild(bot)
    conditions = case_filters(query, guild.id)
    async with bot.db() as session:
        total = await session.scalar(select(func.count()).select_from(ModCase).where(*conditions))
        rows = await session.scalars(
            _paged(
                select(ModCase).where(*conditions).order_by(ModCase.id.desc()),
                query.page,
                query.page_size,
            )
        )
        cases = list(rows)
    return json_response(
        CasePage(
            items=[case_info(case, guild) for case in cases],
            total=total or 0,
            page=query.page,
            page_size=query.page_size,
        )
    )


def _case_id(request: web.Request) -> int:
    raw = request.match_info["case_id"]
    if not raw.isdigit() or not 0 < int(raw) < 2**31:
        raise PanelError(404, "This case does not exist.")
    return int(raw)


async def _load_case(bot: PuszekBot, case_id: int) -> ModCase:
    async with bot.db() as session:
        case = await session.get(ModCase, case_id)
    if case is None or case.guild_id != bot.home_guild_id:
        raise PanelError(404, f"Case #{case_id} does not exist.")
    return case


@require_level(StaffLevel.MODERATOR)
async def get_case(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    case = await _load_case(bot, _case_id(request))
    return json_response(case_info(case, _home_guild(bot)))


def clean_reason(reason: str, action: str) -> str:
    """The reason as ``/case edit`` and the "Edit reason" form accept it."""
    reason = reason.strip()
    limit = NOTE_LIMIT if action == Action.NOTE else REASON_LIMIT
    if not reason:
        raise PanelError(400, "The reason cannot be empty.")
    if len(reason) > limit:
        raise PanelError(400, f"The reason can have at most {limit} characters.")
    return reason


async def _json_body(request: web.Request) -> Any:
    try:
        return await request.json()
    except ValueError:
        raise PanelError(400, "The request body is not valid JSON.") from None


@require_level(StaffLevel.MODERATOR)
async def edit_case_reason(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    user = request[USER]
    case_id = _case_id(request)
    body = await _json_body(request)
    if not isinstance(body, dict):
        raise PanelError(400, "Send a JSON object.")
    reason_body = parse(ReasonBody, body)
    service = get_moderation(bot)
    if service is None:
        raise PanelError(503, "The moderation module is disabled.")
    case = await _load_case(bot, case_id)
    reason = clean_reason(reason_body.reason, case.action)
    old_reason = case.reason
    guild = _home_guild(bot)
    try:
        case = await service.edit_reason(guild, user.member, case_id, reason)
    except UserFacingError as error:
        # The same rule as /case edit: not about yourself or someone above you.
        raise PanelError(403, str(error)) from None
    await record_change(
        bot,
        user.member,
        "case.reason",
        f"case #{case_id}",
        before={"reason": old_reason},
        after={"reason": reason},
    )
    return json_response(case_info(case, guild))


# --- members -----------------------------------------------------------------------------


def find_members(
    members: list[discord.Member], text: str, limit: int = MAX_MEMBER_RESULTS
) -> list[discord.Member]:
    """Members whose ID is ``text`` or whose names contain it; an exact ID comes first."""
    needle = text.strip().casefold()
    if not needle:
        return []
    by_id = [m for m in members if str(m.id) == needle]
    by_name = [
        m
        for m in members
        if m not in by_id
        and any(needle in name.casefold() for name in (m.name, m.display_name, m.global_name or ""))
    ]
    by_name.sort(key=lambda m: m.display_name.casefold())
    return (by_id + by_name)[:limit]


@require_level(StaffLevel.MODERATOR)
async def search_members(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    query = parse(MembersQuery, request.query)
    guild = _home_guild(bot)
    found = find_members(list(guild.members), query.query)
    return json_response(
        MembersResponse(
            members=[
                MemberInfo(
                    id=str(member.id),
                    name=member.name,
                    display_name=member.display_name,
                    avatar=member.display_avatar.url,
                )
                for member in found
            ]
        )
    )


# --- logs --------------------------------------------------------------------------------


def visible_log_channels(bot: PuszekBot, member: discord.Member) -> list[str]:
    """Log channels whose history ``member`` can read on Discord. Unset channels are hidden."""
    visible = []
    for kind in STORED_LOG_CHANNELS:
        channel = bot.modlog.channel_for(kind)
        if channel is None:
            continue
        permissions = channel.permissions_for(member)
        if permissions.view_channel and permissions.read_message_history:
            visible.append(kind.value)
    return visible


def log_filters(query: LogsQuery, guild_id: int, visible: list[str]) -> list[Any]:
    conditions = [LogEvent.guild_id == guild_id, LogEvent.log_channel.in_(visible)]
    if query.log_channel is not None:
        conditions.append(LogEvent.log_channel == query.log_channel)
    if query.kind is not None:
        conditions.append(LogEvent.kind == query.kind)
    if query.subject_id is not None:
        conditions.append(LogEvent.subject_id == query.subject_id)
    if query.actor_id is not None:
        conditions.append(LogEvent.actor_id == query.actor_id)
    if query.text is not None:
        conditions.append(LogEvent.content.icontains(query.text, autoescape=True))
    conditions.extend(_in_range(LogEvent.created_at, query.since, query.until))
    return conditions


@require_level(StaffLevel.MODERATOR)
async def list_logs(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    query = parse(LogsQuery, request.query)
    visible = visible_log_channels(bot, request[USER].member)
    conditions = log_filters(query, bot.home_guild_id, visible)
    async with bot.db() as session:
        total = await session.scalar(select(func.count()).select_from(LogEvent).where(*conditions))
        rows = await session.scalars(
            _paged(
                select(LogEvent).where(*conditions).order_by(LogEvent.id.desc()),
                query.page,
                query.page_size,
            )
        )
        events = list(rows)
    return json_response(
        LogPage(
            items=[
                LogEventInfo(
                    id=event.id,
                    kind=event.kind,
                    log_channel=event.log_channel,
                    channel_id=_id(event.channel_id),
                    subject_id=_id(event.subject_id),
                    actor_id=_id(event.actor_id),
                    content=event.content,
                    created_at=event.created_at,
                )
                for event in events
            ],
            total=total or 0,
            page=query.page,
            page_size=query.page_size,
            channels=visible,
        )
    )


# --- stats -------------------------------------------------------------------------------


def _julian_day(value: datetime) -> float:
    return value.timestamp() / 86400 + UNIX_EPOCH_JULIAN_DAY


def week_index(column: Any, until: datetime) -> Any:
    """Whole weeks between ``column`` and ``until``: 0 is the last seven days."""
    return cast((_julian_day(until) - func.julianday(column)) / 7, Integer)


async def _counts_by_week(
    session: Any, column: Any, until: datetime, *conditions: Any, group: Any = None
) -> dict[tuple[int, Any], int]:
    week = week_index(column, until)
    columns = [week, group] if group is not None else [week]
    rows = await session.execute(
        select(*columns, func.count()).where(*conditions).group_by(*columns)
    )
    if group is None:
        return {(index, None): count for index, count in rows}
    return {(index, key): count for index, key, count in rows}


async def collect_stats(
    bot: PuszekBot, days: int, now: datetime, *, member_log: bool = True
) -> StatsResponse:
    """Counts only: per case type, joins and leaves, rule acceptances, events, by week.

    Joins and leaves come from the member log; without ``member_log`` they are ``None``.
    """
    since = now - timedelta(days=days)
    guild_id = bot.home_guild_id
    week_count = -(-days // 7)
    case_range = [ModCase.guild_id == guild_id, *_in_range(ModCase.created_at, since, now)]
    log_range = [LogEvent.guild_id == guild_id, *_in_range(LogEvent.created_at, since, now)]
    accept_range = [
        OnboardingMember.guild_id == guild_id,
        *_in_range(OnboardingMember.accepted_at, since, now),
    ]
    event_range = [ClubEvent.guild_id == guild_id, *_in_range(ClubEvent.start_at, since, now)]
    check_in_range = [
        ClubEvent.guild_id == guild_id,
        *_in_range(EventAttendance.checked_in_at, since, now),
    ]
    async with bot.db() as session:
        cases = await _counts_by_week(
            session, ModCase.created_at, now, *case_range, group=ModCase.action
        )
        members = (
            await _counts_by_week(
                session,
                LogEvent.created_at,
                now,
                *log_range,
                LogEvent.log_channel == LogChannel.MEMBER.value,
                LogEvent.kind.in_((JOIN_KIND, LEAVE_KIND)),
                group=LogEvent.kind,
            )
            if member_log
            else {}
        )
        accepted = await _counts_by_week(session, OnboardingMember.accepted_at, now, *accept_range)
        check_ins = await _counts_by_week(
            session,
            EventAttendance.checked_in_at,
            now,
            EventAttendance.event_id == ClubEvent.id,
            *check_in_range,
        )
        statuses = dict(
            (
                await session.execute(
                    select(ClubEvent.status, func.count())
                    .where(*event_range)
                    .group_by(ClubEvent.status)
                )
            ).all()
        )
        signups = await session.scalar(
            select(func.count())
            .select_from(EventSignup)
            .join(ClubEvent, EventSignup.event_id == ClubEvent.id)
            .where(*event_range, ClubEvent.status != EventStatus.CANCELLED)
        )

    def total(counts: dict[tuple[int, Any], int], key: Any = None) -> int:
        return sum(count for (_, group), count in counts.items() if group == key)

    def member_count(week: int, kind: str) -> int | None:
        return members.get((week, kind), 0) if member_log else None

    case_totals: dict[str, int] = {}
    cases_by_week: dict[int, dict[str, int]] = {}
    for (week, action), count in sorted(cases.items(), key=lambda item: item[0][1]):
        case_totals[action] = case_totals.get(action, 0) + count
        cases_by_week.setdefault(week, {})[action] = count
    weeks = [
        WeekStats(
            start=max(since, now - timedelta(days=7 * (index + 1))),
            cases=cases_by_week.get(index, {}),
            joins=member_count(index, JOIN_KIND),
            leaves=member_count(index, LEAVE_KIND),
            rules_accepted=accepted.get((index, None), 0),
            check_ins=check_ins.get((index, None), 0),
        )
        for index in reversed(range(week_count))
    ]
    return StatsResponse(
        days=days,
        since=since,
        until=now,
        cases=case_totals,
        joins=total(members, JOIN_KIND) if member_log else None,
        leaves=total(members, LEAVE_KIND) if member_log else None,
        rules_accepted=total(accepted),
        events=EventStats(
            held=sum(statuses.get(status, 0) for status in HELD_EVENT_STATUSES),
            cancelled=statuses.get(EventStatus.CANCELLED, 0),
            signups=signups or 0,
            check_ins=total(check_ins),
        ),
        weeks=weeks,
    )


@require_level(StaffLevel.MODERATOR)
async def stats(request: web.Request) -> web.StreamResponse:
    query = parse(StatsQuery, request.query)
    bot = request.app[PANEL].bot
    member_log = LogChannel.MEMBER.value in visible_log_channels(bot, request[USER].member)
    return json_response(
        await collect_stats(bot, query.days, discord.utils.utcnow(), member_log=member_log)
    )


def add_moderation_routes(app: web.Application) -> None:
    app.router.add_get("/api/cases", list_cases)
    app.router.add_get("/api/cases/{case_id}", get_case)
    app.router.add_patch("/api/cases/{case_id}/reason", edit_case_reason)
    app.router.add_get("/api/members", search_members)
    app.router.add_get("/api/logs", list_logs)
    app.router.add_get("/api/stats", stats)
