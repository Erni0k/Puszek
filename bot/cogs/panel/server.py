"""The panel's HTTP server: Discord login, sessions, CSRF, rate limits and the JSON API.

Every request is checked again: the session must be live, its owner must still be on the
home guild with a staff level, and requests that change something must carry the CSRF
token, the panel's own ``Origin`` and a JSON body.
"""

from __future__ import annotations

import functools
import ipaddress
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import discord
from aiohttp import web
from pydantic import BaseModel

from bot.cogs.panel.audit import record_auth_event
from bot.cogs.panel.oauth import LoginError, LoginFailure, LoginStore, fetch_user_id
from bot.cogs.panel.schemas import (
    ErrorResponse,
    HealthResponse,
    LogoutResponse,
    MeResponse,
    ModuleStatus,
    ServerInfo,
    StatusResponse,
)
from bot.cogs.panel.sessions import ActiveSession, SessionStore
from bot.core.administration import SettingConflictError
from bot.core.cooldowns import CooldownBucket
from bot.core.errors import NotAllowedError, UserFacingError, report_error
from bot.core.modules import PROTECTED_MODULES, module_of
from bot.core.permissions import StaffLevel, staff_level

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

log = logging.getLogger(__name__)

MODULE = "panel"
SESSION_COOKIE = "__Host-puszek_session"
LOGIN_COOKIE = "__Host-puszek_login"
CSRF_HEADER = "X-CSRF-Token"
LOGIN_PATH, CALLBACK_PATH = "/auth/login", "/auth/callback"
# Browsers open these directly, so their errors lead back to the login page, not to JSON.
BROWSER_PATHS = frozenset({LOGIN_PATH, CALLBACK_PATH})
LOGIN_FAILURE_BY_STATUS = {
    403: LoginFailure.NO_ACCESS,
    429: LoginFailure.RATE_LIMITED,
    503: LoginFailure.UNAVAILABLE,
}
# Expected errors of the shared checks; any other UserFacingError answers 400.
USER_ERROR_STATUS: tuple[tuple[type[UserFacingError], int], ...] = (
    (SettingConflictError, 409),
    (NotAllowedError, 403),
)
SAFE_METHODS = frozenset({"GET", "HEAD"})
LOGIN_RATE, API_RATE, RATE_WINDOW = 10, 60, 60
# API requests per client address, checked before the session is looked up.
ADDRESS_RATE = 300
MAX_BODY_BYTES = 64 * 1024
LEVEL_NAMES = {StaffLevel.MODERATOR: "moderator", StaffLevel.ADMIN: "admin"}

CSP = (
    "default-src 'self'; img-src 'self' https://cdn.discordapp.com; frame-ancestors 'none'; "
    "base-uri 'none'; object-src 'none'; form-action 'self'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "Strict-Transport-Security": "max-age=31536000",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Server": "Puszek",
}

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class PanelError(Exception):
    """An expected error, answered as JSON. The message is safe to show."""

    def __init__(
        self,
        status: int,
        message: str,
        *,
        retry_after: float | None = None,
        end_session: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after
        self.end_session = end_session


@dataclass(frozen=True, slots=True)
class PanelUser:
    member: discord.Member
    level: StaffLevel
    session: ActiveSession


class PanelState:
    """Everything the request handlers share. Stored on the app under :data:`PANEL`."""

    def __init__(self, bot: PuszekBot) -> None:
        config = bot.config.panel
        if config.public_url is None:
            raise ValueError("panel.public_url is not set")
        self.bot = bot
        self.config = config
        self.origin = config.public_url
        self.redirect_uri = f"{config.public_url}/auth/callback"
        self.sessions = SessionStore(bot.db, timedelta(hours=config.session_hours))
        self.logins = LoginStore()
        self.login_limit = CooldownBucket(LOGIN_RATE, RATE_WINDOW)
        self.callback_limit = CooldownBucket(LOGIN_RATE, RATE_WINDOW)
        self.api_limit = CooldownBucket(API_RATE, RATE_WINDOW)
        self.address_limit = CooldownBucket(ADDRESS_RATE, RATE_WINDOW)

    def client_address(self, request: web.Request) -> str:
        """The client's address; from the proxy header only when ``trusted_proxy`` is on."""
        if self.config.trusted_proxy:
            forwarded = request.headers.get(self.config.client_ip_header, "")
            # The proxy appends the address it saw, so the last entry is the one to trust.
            last = forwarded.rsplit(",", 1)[-1].strip()
            if last:
                return last
        return request.remote or "unknown"

    def rate_key(self, request: web.Request) -> str:
        """The client address for rate limits. IPv6 counts per /64, the block a single
        connection usually gets, so changing addresses inside it does not reset the limit."""
        address = self.client_address(request)
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return address
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.ipv4_mapped is not None:
                return str(ip.ipv4_mapped)
            return str(ipaddress.IPv6Network((ip, 64), strict=False))
        return str(ip)

    def staff_level_of(self, user_id: int) -> tuple[discord.Member | None, StaffLevel]:
        guild = self.bot.get_guild(self.bot.home_guild_id)
        # Before the bot is ready the member cache may be incomplete, and a missing member
        # would end that person's sessions.
        if guild is None or not self.bot.is_ready():
            raise PanelError(503, "The bot is not connected to the server yet.")
        member = guild.get_member(user_id)
        if member is None:
            return None, StaffLevel.NONE
        return member, staff_level(member, self.bot.config.roles)


PANEL = web.AppKey("panel", PanelState)
USER = web.RequestKey("panel_user", PanelUser)


def is_backend_path(path: str) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in ("/api", "/auth"))


def json_response(model: BaseModel, status: int = 200) -> web.Response:
    return web.Response(
        text=model.model_dump_json(), status=status, content_type="application/json"
    )


def set_cookie(response: web.StreamResponse, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite="Lax"
    )


def clear_cookie(response: web.StreamResponse, name: str) -> None:
    response.del_cookie(name, path="/", secure=True, httponly=True, samesite="Lax")


def login_failed(failure: LoginFailure) -> web.Response:
    """Back to the login page with a fixed code. Nothing from the request goes into the URL
    or the log. Refusals by the rate limit are not logged, so a flood cannot fill the log."""
    if failure is not LoginFailure.RATE_LIMITED:
        log.warning("Panel login failed: %s", failure.value)
    response = web.Response(status=302, headers={"Location": f"/login?error={failure.value}"})
    clear_cookie(response, LOGIN_COOKIE)
    return response


def user_error_status(error: UserFacingError) -> int:
    for kind, status in USER_ERROR_STATUS:
        if isinstance(error, kind):
            return status
    return 400


async def current_session(request: web.Request) -> ActiveSession:
    """The live session of ``request``, rate limited, with the CSRF token checked for changes."""
    panel = request.app[PANEL]
    token = request.cookies.get(SESSION_COOKIE)
    session = await panel.sessions.get(token) if token else None
    if session is None:
        raise PanelError(401, "Log in first.", end_session=bool(token))
    retry_after = panel.api_limit.hit(session.id)
    if retry_after:
        raise PanelError(429, "Too many requests.", retry_after=retry_after)
    if request.method not in SAFE_METHODS and not session.csrf_matches(
        request.headers.get(CSRF_HEADER)
    ):
        raise PanelError(403, "Missing or invalid CSRF token.")
    return session


async def authenticate(request: web.Request, minimum: StaffLevel) -> PanelUser:
    """The session's owner, who must still be staff on the home guild with ``minimum``.

    A member who lost the staff level loses every panel session.
    """
    panel = request.app[PANEL]
    session = await current_session(request)
    member, level = panel.staff_level_of(session.user_id)
    if member is None or level < StaffLevel.MODERATOR:
        await panel.sessions.delete_user(session.user_id)
        raise PanelError(403, "You no longer have access to the panel.", end_session=True)
    if level < minimum:
        raise PanelError(403, f"This needs the {LEVEL_NAMES[minimum]} level.")
    return PanelUser(member, level, session)


def require_level(level: StaffLevel) -> Callable[[Handler], Handler]:
    """Handler decorator: a live session whose owner has at least ``level``."""

    def decorator(handler: Handler) -> Handler:
        @functools.wraps(handler)
        async def wrapper(request: web.Request) -> web.StreamResponse:
            request[USER] = await authenticate(request, level)
            return await handler(request)

        return wrapper

    return decorator


def _route_name(request: web.Request) -> str:
    """The route pattern, never the raw path (which may carry user data)."""
    resource = request.match_info.route.resource
    return resource.canonical if resource is not None else "unknown route"


@web.middleware
async def error_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    try:
        return await handler(request)
    except PanelError as error:
        if request.path in BROWSER_PATHS:
            return login_failed(LOGIN_FAILURE_BY_STATUS.get(error.status, LoginFailure.FAILED))
        response = json_response(ErrorResponse(error=error.message), error.status)
        if error.retry_after is not None:
            response.headers["Retry-After"] = str(max(1, math.ceil(error.retry_after)))
        if error.end_session:
            clear_cookie(response, SESSION_COOKIE)
        return response
    except UserFacingError as error:
        return json_response(ErrorResponse(error=str(error)), user_error_status(error))
    except web.HTTPException as error:
        if error.status < 400:
            raise
        response = json_response(ErrorResponse(error=error.reason), error.status)
        if allow := error.headers.get("Allow"):
            response.headers["Allow"] = allow
        return response
    except Exception as error:
        bot = request.app[PANEL].bot
        try:
            error_id = await report_error(
                bot, error, f"panel {request.method} {_route_name(request)}"
            )
        except Exception:
            log.exception("Failed to report an error")
            error_id = "n/a"
        if request.path in BROWSER_PATHS:
            return login_failed(LoginFailure.FAILED)
        body = ErrorResponse(error="Something went wrong.", error_id=error_id)
        return json_response(body, 500)


@web.middleware
async def guard_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    """Module state, CSRF basics for every change and the rate limits per address."""
    panel = request.app[PANEL]
    path = request.path
    if is_backend_path(path) and path != "/api/health":
        if not panel.bot.modules.is_enabled(MODULE):
            raise PanelError(503, "The panel module is disabled.")
    if request.method not in SAFE_METHODS:
        if request.headers.get("Origin") != panel.origin:
            raise PanelError(403, "Cross-origin request refused.")
        if request.content_type != "application/json":
            raise PanelError(415, "Send the request body as application/json.")
    limit = {LOGIN_PATH: panel.login_limit, CALLBACK_PATH: panel.callback_limit}.get(path)
    if limit is not None:
        retry_after = limit.hit(panel.rate_key(request))
        if retry_after:
            raise PanelError(429, "Too many login attempts.", retry_after=retry_after)
    elif path.startswith("/api/"):
        retry_after = panel.address_limit.hit(panel.rate_key(request))
        if retry_after:
            raise PanelError(429, "Too many requests.", retry_after=retry_after)
    return await handler(request)


async def add_security_headers(request: web.Request, response: web.StreamResponse) -> None:
    response.headers.update(SECURITY_HEADERS)
    if is_backend_path(request.path):
        response.headers["Cache-Control"] = "no-store"


def _client_id(panel: PanelState) -> int:
    client_id = panel.bot.application_id
    if client_id is None:
        raise PanelError(503, "The bot is not connected to Discord yet.")
    return client_id


def _client_secret(panel: PanelState) -> str:
    secret = panel.bot.settings.panel_client_secret
    if secret is None:
        raise PanelError(503, "Panel login is not configured.")
    return secret.get_secret_value()


async def login(request: web.Request) -> web.StreamResponse:
    panel = request.app[PANEL]
    _client_secret(panel)  # fail before sending the user to Discord
    try:
        start = panel.logins.start(_client_id(panel), panel.redirect_uri)
    except LoginError as error:
        return login_failed(error.failure)
    response = web.Response(status=302, headers={"Location": start.authorize_url})
    set_cookie(response, LOGIN_COOKIE, start.binding, max_age=600)
    return response


async def callback(request: web.Request) -> web.StreamResponse:
    panel = request.app[PANEL]
    query = request.query
    try:
        verifier = panel.logins.finish(query.get("state"), request.cookies.get(LOGIN_COOKIE))
        if "error" in query or not query.get("code"):
            raise LoginError(LoginFailure.CANCELLED)
        user_id = await fetch_user_id(
            panel.bot.web,
            client_id=_client_id(panel),
            client_secret=_client_secret(panel),
            code=query["code"],
            verifier=verifier,
            redirect_uri=panel.redirect_uri,
        )
    except LoginError as error:
        return login_failed(error.failure)
    member, level = panel.staff_level_of(user_id)
    if member is None or level < StaffLevel.MODERATOR:
        return login_failed(LoginFailure.NO_ACCESS)
    if previous := request.cookies.get(SESSION_COOKIE):
        await panel.sessions.delete_token(previous)
    session = await panel.sessions.create(user_id)
    await record_auth_event(panel.bot, user_id, "login")
    response = web.Response(status=302, headers={"Location": "/"})
    set_cookie(
        response, SESSION_COOKIE, session.token, int(panel.sessions.lifetime.total_seconds())
    )
    clear_cookie(response, LOGIN_COOKIE)
    return response


async def logout(request: web.Request) -> web.StreamResponse:
    panel = request.app[PANEL]
    session = await current_session(request)
    await panel.sessions.delete(session.id)
    await record_auth_event(panel.bot, session.user_id, "logout")
    response = json_response(LogoutResponse())
    clear_cookie(response, SESSION_COOKIE)
    return response


async def health(request: web.Request) -> web.StreamResponse:
    return json_response(HealthResponse())


@require_level(StaffLevel.MODERATOR)
async def me(request: web.Request) -> web.StreamResponse:
    user = request[USER]
    member = user.member
    guild = member.guild
    return json_response(
        MeResponse(
            id=str(member.id),
            name=member.display_name,
            avatar=member.display_avatar.url,
            level=LEVEL_NAMES[user.level],
            csrf_token=user.session.csrf_token,
            server=ServerInfo(
                name=guild.name, icon=guild.icon.url if guild.icon is not None else None
            ),
        )
    )


def _latency_ms(bot: PuszekBot) -> int | None:
    latency = bot.latency
    return round(latency * 1000) if math.isfinite(latency) else None


@require_level(StaffLevel.MODERATOR)
async def status(request: web.Request) -> web.StreamResponse:
    bot = request.app[PANEL].bot
    guild = bot.get_guild(bot.home_guild_id)
    names = sorted({name for cog in bot.cogs.values() if (name := module_of(cog))})
    uptime = discord.utils.utcnow() - bot.started_at
    return json_response(
        StatusResponse(
            version=bot.settings.puszek_tag or bot.version,
            started_at=bot.started_at,
            uptime_seconds=int(uptime.total_seconds()),
            latency_ms=_latency_ms(bot),
            member_count=guild.member_count if guild is not None else None,
            modules=[
                ModuleStatus(
                    name=name,
                    enabled=bot.modules.is_enabled(name),
                    protected=name in PROTECTED_MODULES,
                )
                for name in names
            ],
        )
    )


def static_handler(root: Path) -> Handler:
    """Files of the built frontend; ``index.html`` for paths the frontend routes itself.

    A missing file (a path whose last part has a dot, such as ``/assets/app.js``) is 404,
    so a stale asset never gets the page in its place.
    """
    root = root.resolve()
    index = root / "index.html"

    async def handler(request: web.Request) -> web.StreamResponse:
        if is_backend_path(request.path):
            raise web.HTTPNotFound()
        tail = request.match_info.get("tail", "")
        if tail:
            candidate = (root / tail).resolve()
            if candidate.is_relative_to(root) and candidate.is_file():
                return web.FileResponse(candidate)
            if "." in tail.rsplit("/", 1)[-1]:
                raise web.HTTPNotFound()
        if not index.is_file():
            raise web.HTTPNotFound()
        # The page names the current asset files, so the browser checks it on every visit.
        return web.FileResponse(index, headers={"Cache-Control": "no-cache"})

    return handler


def create_app(bot: PuszekBot) -> web.Application:
    # Route modules import this one, so they are imported here.
    from bot.cogs.panel import routes_events
    from bot.cogs.panel.routes_moderation import add_moderation_routes
    from bot.cogs.panel.routes_settings import add_routes as add_settings_routes

    app = web.Application(
        middlewares=[error_middleware, guard_middleware], client_max_size=MAX_BODY_BYTES
    )
    state = PanelState(bot)
    app[PANEL] = state
    app.on_response_prepare.append(add_security_headers)
    app.router.add_get("/api/health", health)
    app.router.add_get("/api/me", me)
    app.router.add_get("/api/status", status)
    app.router.add_get(LOGIN_PATH, login)
    app.router.add_get(CALLBACK_PATH, callback)
    app.router.add_post("/auth/logout", logout)
    add_settings_routes(app)
    add_moderation_routes(app)
    routes_events.add_routes(app.router)
    static_dir = state.config.static_dir
    if static_dir.is_dir():
        app.router.add_get("/{tail:.*}", static_handler(static_dir))
    return app
