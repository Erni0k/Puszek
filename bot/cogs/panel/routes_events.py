"""Panel API for events and announcements. The checks and the Discord side live in the
modules' services, so the panel and the commands behave the same."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

import discord
from aiohttp import web
from pydantic import BaseModel, ValidationError

from bot.cogs.announcements.cog import Announcements
from bot.cogs.announcements.logic import clean_text
from bot.cogs.announcements.models import ScheduledAnnouncement
from bot.cogs.announcements.service import (
    POST_PERMISSIONS,
    AnnouncementService,
    Draft,
    check_ping,
    check_post_channel,
)
from bot.cogs.events.cog import Events
from bot.cogs.events.logic import attendance_csv, export_filename, parse_event_times
from bot.cogs.events.models import ClubEvent
from bot.cogs.events.service import EventService, NewEvent, VoiceLike, jump_url
from bot.cogs.panel.audit import record_change
from bot.cogs.panel.schemas import (
    AnnouncementCreate,
    AnnouncementList,
    AnnouncementPreview,
    AnnouncementResult,
    Attendance,
    AttendanceEntry,
    ChannelOption,
    EventCancelled,
    EventCreate,
    EventItem,
    EventList,
    Mentions,
    ScheduledItem,
)
from bot.cogs.panel.server import PANEL, USER, PanelError, json_response, require_level
from bot.core.errors import UserFacingError
from bot.core.permissions import StaffLevel, staff_checks
from bot.utils.time import as_utc, format_local

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from bot.core.bot import PuszekBot


def command_level(command: Any) -> StaffLevel:
    """The level the slash command asks for, so the panel never allows more."""
    (check,) = staff_checks(command)
    return check.level


EVENTS_LEVEL = command_level(Events.list_)
CREATE_EVENT_LEVEL = command_level(Events.create)
CANCEL_EVENT_LEVEL = command_level(Events.cancel)
ATTENDANCE_LEVEL = command_level(Events.export)
ANNOUNCEMENTS_LEVEL = command_level(Announcements.list_scheduled)
ANNOUNCE_LEVEL = command_level(Announcements.announce)
CANCEL_ANNOUNCEMENT_LEVEL = command_level(Announcements.cancel_scheduled)


# --- helpers -----------------------------------------------------------------------------


def _bot(request: web.Request) -> PuszekBot:
    return request.app[PANEL].bot


def _guild(bot: PuszekBot) -> discord.Guild:
    guild = bot.get_guild(bot.home_guild_id)
    if guild is None:
        raise PanelError(503, "The bot is not connected to the server yet.")
    return guild


def _service(bot: PuszekBot, module: str, cog_name: str) -> Any:
    """The module's service; 503 while the module is disabled, as its commands are."""
    cog = bot.get_cog(cog_name)
    if cog is None or not bot.modules.is_enabled(module):
        raise PanelError(503, f"The {module} module is disabled.")
    return cog.service


def _events(request: web.Request) -> EventService:
    return _service(_bot(request), "events", "Events")


def _announcements(request: web.Request) -> AnnouncementService:
    return _service(_bot(request), "announcements", "Announcements")


async def _body[Body: BaseModel](request: web.Request, model: type[Body]) -> Body:
    """The JSON body as ``model``. Errors name the field, never the value sent."""
    try:
        return model.model_validate(await request.json())
    except json.JSONDecodeError:
        raise PanelError(400, "The request body is not valid JSON.") from None
    except ValidationError as error:
        first = error.errors(include_input=False, include_url=False)[0]
        field = ".".join(str(part) for part in first["loc"]) or "body"
        raise PanelError(400, f"Invalid {field}: {first['msg']}.") from None


def _id(request: web.Request, name: str) -> int:
    return int(request.match_info[name])


def _post_channels(guild: discord.Guild, actor: discord.Member) -> list[ChannelOption]:
    """Text channels where both the bot and ``actor`` can post."""
    return [
        ChannelOption(id=str(channel.id), name=channel.name)
        for channel in guild.text_channels
        if channel.permissions_for(guild.me).is_superset(POST_PERMISSIONS)
        and channel.permissions_for(actor).send_messages
    ]


def _voice_channels(guild: discord.Guild, actor: discord.Member) -> list[VoiceLike]:
    """Voice and stage channels ``actor`` can see, as the command's channel picker shows."""
    channels: list[VoiceLike] = [*guild.voice_channels, *guild.stage_channels]
    return [channel for channel in channels if channel.permissions_for(actor).view_channel]


def _local(value: datetime, tz: ZoneInfo) -> str:
    return format_local(as_utc(value), tz)


def event_item(event: ClubEvent, tz: ZoneInfo) -> EventItem:
    return EventItem(
        id=event.id,
        title=event.title,
        description=event.description,
        location=event.location,
        voice_channel_id=str(event.voice_channel_id) if event.voice_channel_id else None,
        channel_id=str(event.channel_id),
        start_at=as_utc(event.start_at),
        end_at=as_utc(event.end_at),
        start_local=_local(event.start_at, tz),
        end_local=_local(event.end_at, tz),
        weekly=event.weekly,
        status=event.status,
        signups=len(event.signups),
        message_url=jump_url(event),
    )


def scheduled_item(row: ScheduledAnnouncement, tz: ZoneInfo) -> ScheduledItem:
    return ScheduledItem(
        id=row.id,
        channel_id=str(row.channel_id),
        role_id=str(row.role_id) if row.role_id is not None else None,
        title=row.title,
        content=row.content,
        send_at=as_utc(row.send_at),
        send_at_local=_local(row.send_at, tz),
        created_by=str(row.created_by),
    )


# --- events ------------------------------------------------------------------------------


@require_level(EVENTS_LEVEL)
async def list_events(request: web.Request) -> web.StreamResponse:
    service = _events(request)
    guild, actor = _guild(service.bot), request[USER].member
    tz = service.tz
    voice = _voice_channels(guild, actor)
    return json_response(
        EventList(
            timezone=str(tz),
            events=[event_item(event, tz) for event in await service.upcoming()],
            channels=_post_channels(guild, actor),
            voice_channels=[ChannelOption(id=str(c.id), name=c.name) for c in voice],
        )
    )


@require_level(CREATE_EVENT_LEVEL)
async def create_event(request: web.Request) -> web.StreamResponse:
    service = _events(request)
    body = await _body(request, EventCreate)
    guild, actor = _guild(service.bot), request[USER].member
    start_at, end_at = parse_event_times(body.start, body.end, service.tz)
    voice_channel = None
    if body.voice_channel_id is not None:
        voice_channel = guild.get_channel(int(body.voice_channel_id))
        if (
            not isinstance(voice_channel, VoiceLike)
            or not voice_channel.permissions_for(actor).view_channel
        ):
            raise UserFacingError("Pick a voice or stage channel on this server.")
    announce_in = None
    if body.channel_id is not None:
        announce_in = guild.get_channel(int(body.channel_id))
        if not isinstance(announce_in, discord.TextChannel):
            raise UserFacingError("The announcement channel must be a text channel here.")
    new = NewEvent(
        title=body.title,
        description=body.description,
        start_at=start_at,
        end_at=end_at,
        location=body.location,
        voice_channel=voice_channel,
        announce_in=announce_in,
        weekly=body.weekly,
    )
    event = await service.create(guild, actor, new)
    item = event_item(event, service.tz)
    await record_change(
        service.bot,
        actor,
        "events.create",
        f"event #{event.id}",
        after=item.model_dump(mode="json", exclude={"signups", "status"}),
    )
    return json_response(item, 201)


@require_level(CANCEL_EVENT_LEVEL)
async def cancel_event(request: web.Request) -> web.StreamResponse:
    service = _events(request)
    guild, actor = _guild(service.bot), request[USER].member
    before = await service.load_event(_id(request, "event_id"))
    event, notified = await service.cancel(guild, before.id)
    await record_change(
        service.bot,
        actor,
        "events.cancel",
        f"event #{event.id}",
        before={"status": before.status, "weekly": before.weekly},
        after={"status": event.status, "weekly": event.weekly, "notified": notified},
    )
    return json_response(EventCancelled(event=event_item(event, service.tz), notified=notified))


@require_level(ATTENDANCE_LEVEL)
async def event_attendance(request: web.Request) -> web.StreamResponse:
    """JSON, or with ``?format=csv`` the same file as ``/event attendance export``."""
    service = _events(request)
    tz = service.tz
    event, rows = await service.attendance(_guild(service.bot), _id(request, "event_id"))
    if request.query.get("format") == "csv":
        return web.Response(
            body=attendance_csv(rows, tz),
            content_type="text/csv",
            charset="utf-8",
            headers={"Content-Disposition": f'attachment; filename="{export_filename(event, tz)}"'},
        )
    return json_response(
        Attendance(
            timezone=str(tz),
            event=event_item(event, tz),
            rows=[
                AttendanceEntry(
                    user_id=str(row.user_id),
                    name=row.name,
                    signed_up=row.signed_up,
                    checked_in=row.checked_in_at is not None,
                    checked_in_at=_local(row.checked_in_at, tz) if row.checked_in_at else None,
                )
                for row in rows
            ],
        )
    )


# --- announcements -----------------------------------------------------------------------


@require_level(ANNOUNCEMENTS_LEVEL)
async def list_announcements(request: web.Request) -> web.StreamResponse:
    service = _announcements(request)
    guild, actor = _guild(service.bot), request[USER].member
    tz = service.bot.config.tz
    roles = sorted(
        (role for role in guild.roles if not role.is_default()),
        key=lambda role: role.position,
        reverse=True,
    )
    return json_response(
        AnnouncementList(
            timezone=str(tz),
            scheduled=[scheduled_item(row, tz) for row in await service.pending()],
            channels=_post_channels(guild, actor),
            roles=[ChannelOption(id=str(role.id), name=role.name) for role in roles],
        )
    )


def _mentions(allowed: discord.AllowedMentions) -> Mentions:
    roles = allowed.roles if isinstance(allowed.roles, list) else []
    return Mentions(
        everyone=bool(allowed.everyone),
        users=bool(allowed.users),
        roles=[str(role.id) for role in roles],
    )


@require_level(ANNOUNCE_LEVEL)
async def create_announcement(request: web.Request) -> web.StreamResponse:
    """Post now, schedule, or with ``dry_run`` only show the message. The checks are the
    ones ``/announce`` makes."""
    service = _announcements(request)
    body = await _body(request, AnnouncementCreate)
    guild, actor = _guild(service.bot), request[USER].member
    tz = service.bot.config.tz
    channel = check_post_channel(guild.get_channel_or_thread(int(body.channel_id)), guild, actor)
    role = None
    if body.role_id is not None:
        role = guild.get_role(int(body.role_id))
        if role is None:
            raise UserFacingError("There is no such role.")
        check_ping(role)
    title, content = clean_text(body.title, body.content)
    send_at = service.parse_send_at(body.send_at) if body.send_at is not None else None
    draft = Draft(
        author_id=actor.id,
        channel_id=channel.id,
        role_id=role.id if role is not None else None,
        send_at=send_at,
        title=title,
        content=content,
    )
    shown = service.preview(guild, draft)
    preview = AnnouncementPreview(
        channel_id=str(channel.id),
        channel_name=channel.name,
        role_id=body.role_id,
        role_name=role.name if role is not None else None,
        content=shown.content,
        embed_title=shown.embed.title,
        embed_description=shown.embed.description,
        allowed_mentions=_mentions(shown.allowed_mentions),
        warning=shown.warning,
        send_at=send_at,
        send_at_local=_local(send_at, tz) if send_at is not None else None,
    )
    if body.dry_run:
        return json_response(AnnouncementResult(status="preview", preview=preview))
    result = await service.submit(guild, actor, draft)
    after = {
        "channel_id": preview.channel_id,
        "role_id": preview.role_id,
        "title": title,
        "content": content,
    }
    if isinstance(result, ScheduledAnnouncement):
        item = scheduled_item(result, tz)
        await record_change(
            service.bot,
            actor,
            "announcements.schedule",
            f"announcement #{result.id}",
            after={**after, "send_at": item.send_at_local},
        )
        answer = AnnouncementResult(status="scheduled", preview=preview, scheduled=item)
        return json_response(answer, 201)
    await record_change(
        service.bot,
        actor,
        "announcements.post",
        f"message {result.id}",
        after={**after, "message_url": result.jump_url},
    )
    answer = AnnouncementResult(status="posted", preview=preview, message_url=result.jump_url)
    return json_response(answer, 201)


@require_level(CANCEL_ANNOUNCEMENT_LEVEL)
async def cancel_announcement(request: web.Request) -> web.StreamResponse:
    service = _announcements(request)
    row = await service.cancel(_id(request, "announcement_id"))
    item = scheduled_item(row, service.bot.config.tz)
    await record_change(
        service.bot,
        request[USER].member,
        "announcements.cancel",
        f"announcement #{row.id}",
        before=item.model_dump(mode="json"),
    )
    return json_response(item)


def add_routes(router: web.UrlDispatcher) -> None:
    router.add_get("/api/events", list_events)
    router.add_post("/api/events", create_event)
    router.add_delete(r"/api/events/{event_id:\d{1,9}}", cancel_event)
    router.add_get(r"/api/events/{event_id:\d{1,9}}/attendance", event_attendance)
    router.add_get("/api/announcements", list_announcements)
    router.add_post("/api/announcements", create_announcement)
    router.add_delete(r"/api/announcements/{announcement_id:\d{1,9}}", cancel_announcement)
