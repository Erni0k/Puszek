from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import aiohttp
import discord
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from multidict import CIMultiDict, CIMultiDictProxy
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, update
from yarl import URL

from bot.cogs.panel.audit import record_change
from bot.cogs.panel.cog import Panel
from bot.cogs.panel.models import PanelAudit, PanelSession
from bot.cogs.panel.oauth import ME_URL, TOKEN_URL, LoginStore, code_challenge
from bot.cogs.panel.server import (
    CSRF_HEADER,
    LOGIN_COOKIE,
    PANEL,
    SESSION_COOKIE,
    create_app,
    require_level,
)
from bot.cogs.panel.sessions import (
    MAX_SESSIONS_PER_USER,
    SessionStore,
    delete_all_sessions,
    delete_expired_sessions,
)
from bot.config import BotConfig, PanelConfig
from bot.core import models as core_models  # noqa: F401 - registers core tables
from bot.core.http import HttpClient, HttpResponse
from bot.core.logging import SecretRedactingFilter
from bot.core.modlog import LogChannel
from bot.core.modules import ModuleRegistry
from bot.core.permissions import StaffLevel
from bot.db.base import Base, create_engine, create_session_factory

GUILD_ID = 42
APP_ID = 777
PUBLIC_URL = "https://puszek.example.ts.net"
BOARD_ROLE, MOD_ROLE = 600, 601
ADMIN_ID, MOD_ID, MEMBER_ID = 1001, 1002, 1003
CLIENT_SECRET = "client-secret-0123456789abcdef"
ACCESS_TOKEN = "user-access-token-abcdef0123456789"
CODE = "authorization-code-0123456789"


def http_response(body: object, status: int = 200, url: str = TOKEN_URL) -> HttpResponse:
    return HttpResponse(
        status=status,
        url=URL(url),
        headers=CIMultiDictProxy(CIMultiDict()),
        body=json.dumps(body).encode(),
    )


class FakeGuild:
    def __init__(self) -> None:
        self.id = GUILD_ID
        self.name = "Koło <b>Cyber</b>"
        self.icon: SimpleNamespace | None = SimpleNamespace(
            url=f"https://cdn.discordapp.com/icons/{GUILD_ID}/i.png"
        )
        self.owner_id = 1
        self.member_count = 123
        self.members: dict[int, discord.Member] = {}

    def get_member(self, user_id: int) -> discord.Member | None:
        return self.members.get(user_id)

    def add(self, user_id: int, *role_ids: int) -> discord.Member:
        member = MagicMock(spec=discord.Member)
        member.id = user_id
        member.guild = self
        member.roles = [SimpleNamespace(id=role_id) for role_id in role_ids]
        member.display_name = f"user{user_id}"
        member.display_avatar.url = f"https://cdn.discordapp.com/avatars/{user_id}/a.png"
        member.__str__.return_value = f"user{user_id}"
        self.members[user_id] = member
        return member


class FakeBot:
    def __init__(self, db, panel: PanelConfig) -> None:
        self.config = BotConfig(
            roles={"board": [BOARD_ROLE], "moderators": [MOD_ROLE]}, panel=panel
        )
        self.settings = SimpleNamespace(
            panel_client_secret=SecretStr(CLIENT_SECRET), puszek_tag="sha-1a2b3c4"
        )
        self.db = db
        self.modules = ModuleRegistry(db)
        self.modlog = SimpleNamespace(send=AsyncMock())
        self.web = SimpleNamespace(post=AsyncMock(), get=AsyncMock())
        self.home_guild_id = GUILD_ID
        self.application_id = APP_ID
        self.secrets = [CLIENT_SECRET]
        self.latency = 0.0421
        self.started_at = datetime.now(UTC) - timedelta(hours=2)
        self.version = "0.1.0"
        self.cogs: dict[str, object] = {}
        self.ready = True
        self.guild = FakeGuild()
        self.guild.add(ADMIN_ID, BOARD_ROLE)
        self.guild.add(MOD_ID, MOD_ROLE)
        self.guild.add(MEMBER_ID)
        self.answer_discord(MOD_ID)

    def is_ready(self) -> bool:
        return self.ready

    def get_guild(self, guild_id: int) -> FakeGuild | None:
        return self.guild if guild_id == GUILD_ID else None

    def answer_discord(self, user_id: int) -> None:
        self.web.post.return_value = http_response({"access_token": ACCESS_TOKEN})
        self.web.get.return_value = http_response({"id": str(user_id)}, url=ME_URL)


@pytest.fixture
async def db(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_session_factory(engine)
    await engine.dispose()


def panel_config(**overrides) -> PanelConfig:
    return PanelConfig(**{"enabled": True, "public_url": PUBLIC_URL, **overrides})


@pytest.fixture
def bot(db) -> FakeBot:
    return FakeBot(db, panel_config())


async def failing(request: web.Request) -> web.StreamResponse:
    raise RuntimeError(f"boom {CLIENT_SECRET}")


async def admin_only(request: web.Request) -> web.StreamResponse:
    return web.json_response({"ok": True})


def build_app(bot: FakeBot) -> web.Application:
    app = create_app(bot)  # type: ignore[arg-type]
    app.router.add_get("/api/test/fail", failing)
    app.router.add_get("/api/test/admin", require_level(StaffLevel.ADMIN)(admin_only))
    return app


async def make_client(app: web.Application) -> TestClient:
    client = TestClient(TestServer(app), cookie_jar=aiohttp.DummyCookieJar())
    await client.start_server()
    return client


@pytest.fixture
async def client(bot):
    client = await make_client(build_app(bot))
    yield client
    await client.close()


def cookie(name: str, value: str) -> dict[str, str]:
    return {"Cookie": f"{name}={value}"}


async def start_login(client: TestClient) -> tuple[dict[str, list[str]], str]:
    response = await client.get("/auth/login", allow_redirects=False)
    assert response.status == 302
    query = parse_qs(urlsplit(response.headers["Location"]).query)
    return query, response.cookies[LOGIN_COOKIE].value


async def callback(client: TestClient, state: str, binding: str | None, **params: str):
    headers = cookie(LOGIN_COOKIE, binding) if binding else {}
    return await client.get(
        "/auth/callback",
        params={"code": CODE, "state": state, **params},
        headers=headers,
        allow_redirects=False,
    )


async def log_in(client: TestClient, bot: FakeBot, user_id: int = MOD_ID) -> str:
    bot.answer_discord(user_id)
    query, binding = await start_login(client)
    response = await callback(client, query["state"][0], binding)
    assert response.status == 302
    return response.cookies[SESSION_COOKIE].value


async def csrf_for(client: TestClient, session: str) -> str:
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    return (await response.json())["csrf_token"]


def login_failure(response: aiohttp.ClientResponse) -> str | None:
    """The code the callback sent the browser to the login page with, or ``None``."""
    if response.status != 302:
        return None
    location = urlsplit(response.headers["Location"])
    if location.path != "/login" or set(parse_qs(location.query)) != {"error"}:
        return None
    return parse_qs(location.query)["error"][0]


def unsafe_headers(session: str | None, csrf: str | None = None, **extra: str) -> dict[str, str]:
    headers = {"Origin": PUBLIC_URL, "Content-Type": "application/json"}
    if session is not None:
        headers.update(cookie(SESSION_COOKIE, session))
    if csrf is not None:
        headers[CSRF_HEADER] = csrf
    headers.update(extra)
    return headers


# Login


async def test_login_redirects_to_discord_with_pkce(client) -> None:
    query, binding = await start_login(client)
    assert query["scope"] == ["identify"]
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [str(APP_ID)]
    assert query["redirect_uri"] == [f"{PUBLIC_URL}/auth/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["state"][0]) >= 32
    assert binding


async def test_callback_sends_the_verifier_and_drops_the_token(client, bot, db) -> None:
    query, binding = await start_login(client)
    response = await callback(client, query["state"][0], binding)

    assert response.status == 302
    assert response.headers["Location"] == "/"
    form = bot.web.post.await_args.kwargs["data"]
    assert bot.web.post.await_args.args[0] == TOKEN_URL
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == CODE
    assert code_challenge(form["code_verifier"]) == query["code_challenge"][0]
    assert form["client_secret"] == CLIENT_SECRET
    assert bot.web.get.await_args.kwargs["headers"] == {"Authorization": f"Bearer {ACCESS_TOKEN}"}

    morsel = response.cookies[SESSION_COOKIE]
    assert morsel["httponly"] and morsel["secure"]
    assert morsel["samesite"] == "Lax"
    assert morsel["path"] == "/"
    assert morsel["max-age"] == str(8 * 3600)
    assert response.cookies[LOGIN_COOKIE].value == ""

    async with db() as session:
        rows = (await session.scalars(select(PanelSession))).all()
        audit = (await session.scalars(select(PanelAudit))).all()
    assert [row.user_id for row in rows] == [MOD_ID]
    assert rows[0].token_hash != morsel.value
    stored = " ".join(f"{row.token_hash} {row.csrf_hash}" for row in rows)
    assert ACCESS_TOKEN not in stored and morsel.value not in stored
    assert [(a.actor_id, a.action) for a in audit] == [(MOD_ID, "login")]
    bot.modlog.send.assert_not_awaited()


async def test_unknown_state_is_refused_without_calling_discord(client, bot) -> None:
    _, binding = await start_login(client)
    response = await callback(client, "made-up-state", binding)
    assert login_failure(response) == "expired"
    assert response.cookies[LOGIN_COOKIE].value == ""
    bot.web.post.assert_not_awaited()


async def test_state_works_only_once(client, bot) -> None:
    query, binding = await start_login(client)
    assert (await callback(client, query["state"][0], binding)).status == 302
    again = await callback(client, query["state"][0], binding)
    assert login_failure(again) == "expired"
    assert bot.web.post.await_count == 1


async def test_state_is_bound_to_the_browser(client, bot) -> None:
    query, _ = await start_login(client)
    assert login_failure(await callback(client, query["state"][0], None)) == "browser"
    query, _ = await start_login(client)
    assert login_failure(await callback(client, query["state"][0], "other-browser")) == "browser"
    bot.web.post.assert_not_awaited()


async def test_state_expires_after_ten_minutes(client, bot) -> None:
    now = [0.0]
    client.app[PANEL].logins = LoginStore(clock=lambda: now[0])
    query, binding = await start_login(client)
    now[0] += 601
    assert login_failure(await callback(client, query["state"][0], binding)) == "expired"
    bot.web.post.assert_not_awaited()


async def test_cancelled_login_uses_up_the_state(client, bot) -> None:
    query, binding = await start_login(client)
    response = await callback(client, query["state"][0], binding, error="access_denied")
    assert login_failure(response) == "cancelled"
    assert login_failure(await callback(client, query["state"][0], binding)) == "expired"
    bot.web.post.assert_not_awaited()


async def test_discord_refusing_the_code(client, bot) -> None:
    bot.web.post.return_value = http_response({"error": "invalid_grant"}, status=400)
    query, binding = await start_login(client)
    response = await callback(client, query["state"][0], binding)
    assert login_failure(response) == "discord"
    bot.web.get.assert_not_awaited()


async def test_non_staff_cannot_log_in(client, bot, db) -> None:
    for user_id in (MEMBER_ID, 99999):  # a member without staff roles, someone not on the server
        bot.answer_discord(user_id)
        query, binding = await start_login(client)
        response = await callback(client, query["state"][0], binding)
        assert login_failure(response) == "no_access"
        assert SESSION_COOKIE not in response.cookies
    async with db() as session:
        assert (await session.scalars(select(PanelSession))).all() == []


async def test_failed_login_goes_to_the_login_page_with_a_fixed_code(client, bot, caplog) -> None:
    caplog.set_level(logging.INFO)
    _, binding = await start_login(client)
    hostile = '"><script>alert(1)</script>'
    response = await client.get(
        "/auth/callback",
        params={"code": hostile, "state": hostile, "error_description": hostile},
        headers=cookie(LOGIN_COOKIE, binding),
        allow_redirects=False,
    )
    assert response.status == 302
    assert response.headers["Location"] == "/login?error=expired"
    assert response.headers["Cache-Control"] == "no-store"
    assert [r.getMessage() for r in caplog.records if r.name == "bot.cogs.panel.server"] == [
        "Panel login failed: expired"
    ]
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("bot."))
    assert hostile not in logged and binding not in logged


async def test_refused_login_is_logged_without_the_account(client, bot, caplog) -> None:
    caplog.set_level(logging.INFO)
    bot.answer_discord(MEMBER_ID)
    query, binding = await start_login(client)
    await callback(client, query["state"][0], binding)
    # The test server writes an access log; the server the cog starts has none.
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("bot."))
    assert "Panel login failed: no_access" in logged
    for value in (str(MEMBER_ID), CODE, ACCESS_TOKEN, CLIENT_SECRET, query["state"][0]):
        assert value not in logged


async def test_unexpected_error_in_the_callback(client, bot) -> None:
    bot.web.post.side_effect = RuntimeError("boom")
    query, binding = await start_login(client)
    response = await callback(client, query["state"][0], binding)
    assert login_failure(response) == "failed"
    assert bot.modlog.send.await_args.args[0] is LogChannel.BOT_ERRORS


async def test_login_without_client_secret(client, bot) -> None:
    bot.settings.panel_client_secret = None
    response = await client.get("/auth/login", allow_redirects=False)
    assert login_failure(response) == "unavailable"


# Sessions and levels


async def test_me(client, bot) -> None:
    session = await log_in(client, bot, ADMIN_ID)
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    body = await response.json()
    assert response.status == 200
    assert body["id"] == str(ADMIN_ID)
    assert body["name"] == f"user{ADMIN_ID}"
    assert body["avatar"].startswith("https://cdn.discordapp.com/")
    assert body["level"] == "admin"
    assert len(body["csrf_token"]) == 64
    assert body["server"] == {
        "name": "Koło <b>Cyber</b>",
        "icon": f"https://cdn.discordapp.com/icons/{GUILD_ID}/i.png",
    }


async def test_me_without_a_server_icon(client, bot) -> None:
    bot.guild.icon = None
    session = await log_in(client, bot, MOD_ID)
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    assert (await response.json())["server"]["icon"] is None


async def test_status(client, bot) -> None:
    bot.cogs = {"Panel": Panel(bot)}  # type: ignore[arg-type]
    await bot.modules.set_enabled("feeds", False)
    bot.cogs["Feeds"] = type("Feeds", (), {"__module__": "bot.cogs.feeds.cog"})()
    session = await log_in(client, bot)
    response = await client.get("/api/status", headers=cookie(SESSION_COOKIE, session))
    body = await response.json()
    assert response.status == 200
    assert body["version"] == "sha-1a2b3c4"
    assert body["latency_ms"] == 42
    assert body["member_count"] == 123
    assert 7100 < body["uptime_seconds"] < 7300
    assert body["modules"] == [
        {"name": "feeds", "enabled": False, "protected": False},
        {"name": "panel", "enabled": True, "protected": False},
    ]


async def test_version_falls_back_to_the_package_version(client, bot) -> None:
    bot.settings.puszek_tag = None
    session = await log_in(client, bot)
    response = await client.get("/api/status", headers=cookie(SESSION_COOKIE, session))
    assert (await response.json())["version"] == "0.1.0"


async def test_api_needs_a_session(client) -> None:
    for path in ("/api/me", "/api/status"):
        response = await client.get(path)
        assert response.status == 401
        assert await response.json() == {"error": "Log in first.", "error_id": None}
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, "forged"))
    assert response.status == 401
    assert response.cookies[SESSION_COOKIE].value == ""


async def test_every_api_route_needs_a_session(client) -> None:
    checked = 0
    for route in client.app.router.routes():
        info = route.resource.get_info() if route.resource is not None else {}
        path = info.get("path") or info.get("formatter", "")
        if not path.startswith("/api/") or path.startswith("/api/test/") or route.method == "HEAD":
            continue
        if path == "/api/health":
            continue
        url = re.sub(r"\{[^}]+\}", "1", path)
        response = await client.request(route.method, url, headers=unsafe_headers(None), data="{}")
        assert response.status == 401, (route.method, path)
        checked += 1
    assert checked >= 20


async def test_expired_session(client, bot, db) -> None:
    session = await log_in(client, bot)
    async with db() as s, s.begin():
        await s.execute(update(PanelSession).values(expires_at=datetime.now(UTC)))
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    assert response.status == 401
    async with db() as s:
        assert (await s.scalars(select(PanelSession))).all() == []


async def test_removed_role_ends_every_session(client, bot, db) -> None:
    first = await log_in(client, bot)
    second = await log_in(client, bot)
    bot.guild.members[MOD_ID].roles = []

    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, first))
    assert response.status == 403
    assert response.cookies[SESSION_COOKIE].value == ""
    async with db() as s:
        assert (await s.scalars(select(PanelSession))).all() == []
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, second))
    assert response.status == 401


async def test_member_who_left_loses_access(client, bot) -> None:
    session = await log_in(client, bot)
    del bot.guild.members[MOD_ID]
    response = await client.get("/api/status", headers=cookie(SESSION_COOKIE, session))
    assert response.status == 403


async def test_admin_level(client, bot) -> None:
    moderator = await log_in(client, bot, MOD_ID)
    admin = await log_in(client, bot, ADMIN_ID)
    response = await client.get("/api/test/admin", headers=cookie(SESSION_COOKIE, moderator))
    assert response.status == 403
    assert "admin" in (await response.json())["error"]
    response = await client.get("/api/test/admin", headers=cookie(SESSION_COOKIE, admin))
    assert response.status == 200
    # A moderator without the admin level keeps the session.
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, moderator))
    assert response.status == 200


async def test_at_most_five_sessions_per_user(db) -> None:
    now = [datetime(2026, 12, 19, tzinfo=UTC)]

    def clock() -> datetime:
        now[0] += timedelta(seconds=1)
        return now[0]

    store = SessionStore(db, timedelta(hours=8), clock=clock)
    sessions = [await store.create(MOD_ID) for _ in range(MAX_SESSIONS_PER_USER + 2)]
    other = await store.create(ADMIN_ID)
    assert await store.get(sessions[0].token) is None
    assert await store.get(sessions[1].token) is None
    for session in sessions[2:]:
        assert await store.get(session.token) is not None
    assert await store.get(other.token) is not None


async def test_expired_sessions_are_deleted(db) -> None:
    now = datetime(2026, 12, 19, tzinfo=UTC)
    store = SessionStore(db, timedelta(hours=8), clock=lambda: now)
    old = await store.create(MOD_ID)
    current = await store.create(ADMIN_ID)
    async with db() as s, s.begin():
        await s.execute(
            update(PanelSession)
            .where(PanelSession.id == old.id)
            .values(expires_at=now - timedelta(minutes=1))
        )
    assert await delete_expired_sessions(db, now) == 1
    async with db() as s:
        assert [row.id for row in await s.scalars(select(PanelSession))] == [current.id]
    assert await delete_all_sessions(db) == 1


async def test_cog_deletes_expired_sessions(db, unused_tcp_port) -> None:
    bot = FakeBot(db, panel_config(port=unused_tcp_port))
    bot.web = cog_bot(panel_config()).web
    store = SessionStore(db, timedelta(hours=8))
    session = await store.create(MOD_ID)
    async with db() as s, s.begin():
        await s.execute(update(PanelSession).values(expires_at=datetime.now(UTC)))
    cog = Panel(bot)  # type: ignore[arg-type]
    await cog.cog_load()
    try:
        assert cog.purge_sessions.is_running()
        await cog.purge_sessions()
        assert await store.get(session.token) is None
        async with db() as s:
            assert (await s.scalars(select(PanelSession))).all() == []
    finally:
        await cog.cog_unload()
        await bot.web.close()
    assert not cog.purge_sessions.is_running()


async def test_bot_not_connected_yet(client, bot) -> None:
    session = await log_in(client, bot)
    bot.guild = None
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    assert response.status == 503


async def test_member_cache_not_ready_keeps_sessions(client, bot, db) -> None:
    session = await log_in(client, bot)
    bot.ready = False
    del bot.guild.members[MOD_ID]  # not cached yet
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    assert response.status == 503
    async with db() as s:
        assert len((await s.scalars(select(PanelSession))).all()) == 1


async def test_new_login_ends_the_browsers_previous_session(client, bot, db) -> None:
    old = await log_in(client, bot)
    bot.answer_discord(ADMIN_ID)
    query, binding = await start_login(client)
    headers = {"Cookie": f"{LOGIN_COOKIE}={binding}; {SESSION_COOKIE}={old}"}
    response = await client.get(
        "/auth/callback",
        params={"code": CODE, "state": query["state"][0]},
        headers=headers,
        allow_redirects=False,
    )
    assert response.status == 302
    async with db() as s:
        rows = (await s.scalars(select(PanelSession))).all()
    assert [row.user_id for row in rows] == [ADMIN_ID]


# CSRF


async def test_logout(client, bot, db) -> None:
    session = await log_in(client, bot)
    csrf = await csrf_for(client, session)
    response = await client.post("/auth/logout", headers=unsafe_headers(session, csrf), data="{}")
    assert response.status == 200
    assert await response.json() == {"status": "logged_out"}
    assert response.cookies[SESSION_COOKIE].value == ""
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    assert response.status == 401
    async with db() as s:
        actions = [a.action for a in (await s.scalars(select(PanelAudit))).all()]
    assert actions == ["login", "logout"]


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"csrf": None}, 403),
        ({"csrf": "0" * 64}, 403),
        ({"Origin": None}, 403),
        ({"Origin": "https://evil.example"}, 403),
        ({"Origin": "null"}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
    ],
)
async def test_changes_need_csrf_origin_and_json(client, bot, db, change, status) -> None:
    session = await log_in(client, bot)
    csrf = await csrf_for(client, session)
    headers = unsafe_headers(session, None if "csrf" in change and change["csrf"] is None else csrf)
    if change.get("csrf"):
        headers[CSRF_HEADER] = change["csrf"]
    for name in ("Origin", "Content-Type"):
        if name in change:
            if change[name] is None:
                del headers[name]
            else:
                headers[name] = change[name]
    response = await client.post("/auth/logout", headers=headers, data="{}")
    assert response.status == status
    async with db() as s:
        assert len((await s.scalars(select(PanelSession))).all()) == 1


async def test_csrf_token_of_another_session(client, bot) -> None:
    mine = await log_in(client, bot)
    other = await log_in(client, bot, ADMIN_ID)
    response = await client.post(
        "/auth/logout", headers=unsafe_headers(mine, await csrf_for(client, other)), data="{}"
    )
    assert response.status == 403


# Headers, errors, module state


async def test_security_headers(client, bot) -> None:
    for path in ("/api/health", "/auth/login", "/api/me", "/api/nothing"):
        response = await client.get(path, allow_redirects=False)
        headers = response.headers
        csp = headers["Content-Security-Policy"]
        assert "default-src 'self'" in csp
        assert "img-src 'self' https://cdn.discordapp.com" in csp
        assert "frame-ancestors 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "object-src 'none'" in csp
        assert headers["Strict-Transport-Security"].startswith("max-age=")
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["Cache-Control"] == "no-store"
        assert "aiohttp" not in headers.get("Server", "")


async def test_health(client) -> None:
    response = await client.get("/api/health")
    assert response.status == 200
    assert await response.json() == {"status": "ok"}


async def test_unknown_route_is_json(client) -> None:
    response = await client.get("/api/nothing")
    assert response.status == 404
    assert (await response.json())["error_id"] is None
    response = await client.put("/api/health", headers=unsafe_headers(None), data="{}")
    assert response.status == 405


async def test_unexpected_error_has_an_id_and_no_traceback(client, bot) -> None:
    response = await client.get("/api/test/fail")
    body = await response.json()
    assert response.status == 500
    assert set(body) == {"error", "error_id"}
    assert len(body["error_id"]) == 8
    text = json.dumps(body)
    assert "boom" not in text and "Traceback" not in text and CLIENT_SECRET not in text
    kind, kwargs = bot.modlog.send.await_args.args[0], bot.modlog.send.await_args.kwargs
    assert kind is LogChannel.BOT_ERRORS
    assert CLIENT_SECRET not in str(kwargs)


async def test_disabled_module_answers_503(client, bot) -> None:
    session = await log_in(client, bot)
    await bot.modules.set_enabled("panel", False)
    assert (await client.get("/api/health")).status == 200
    for path in ("/api/me", "/api/status"):
        response = await client.get(path, headers=cookie(SESSION_COOKIE, session))
        assert response.status == 503, path
    for path in ("/auth/login", "/auth/callback"):
        response = await client.get(path, allow_redirects=False)
        assert login_failure(response) == "unavailable", path


# Rate limits


async def test_login_rate_limit_per_address(client) -> None:
    for _ in range(10):
        response = await client.get("/auth/login", allow_redirects=False)
        assert login_failure(response) is None and response.status == 302
    response = await client.get("/auth/login", allow_redirects=False)
    assert login_failure(response) == "rate_limited"
    # The proxy header is ignored without trusted_proxy.
    response = await client.get(
        "/auth/login", headers={"X-Forwarded-For": "203.0.113.9"}, allow_redirects=False
    )
    assert login_failure(response) == "rate_limited"
    for _ in range(10):
        response = await client.get("/auth/callback", allow_redirects=False)
        assert login_failure(response) == "expired"
    response = await client.get("/auth/callback", allow_redirects=False)
    assert login_failure(response) == "rate_limited"


async def test_rate_limited_logins_are_not_logged(client, caplog) -> None:
    caplog.set_level(logging.INFO)
    for _ in range(10):
        await client.get("/auth/callback", allow_redirects=False)
    caplog.clear()
    for _ in range(50):
        response = await client.get("/auth/callback", allow_redirects=False)
        assert login_failure(response) == "rate_limited"
    assert not [r for r in caplog.records if r.name == "bot.cogs.panel.server"]


async def test_login_rate_limit_behind_a_trusted_proxy(db) -> None:
    bot = FakeBot(db, panel_config(trusted_proxy=True))
    client = await make_client(build_app(bot))
    try:
        for _ in range(10):
            headers = {"X-Forwarded-For": "198.51.100.1, 203.0.113.1"}
            response = await client.get("/auth/login", headers=headers, allow_redirects=False)
            assert login_failure(response) is None
        headers = {"X-Forwarded-For": "203.0.113.1"}
        response = await client.get("/auth/login", headers=headers, allow_redirects=False)
        assert login_failure(response) == "rate_limited"
        # A spoofed first entry does not change the address the proxy saw.
        headers = {"X-Forwarded-For": "192.0.2.50, 203.0.113.1"}
        response = await client.get("/auth/login", headers=headers, allow_redirects=False)
        assert login_failure(response) == "rate_limited"
        headers = {"X-Forwarded-For": "203.0.113.2"}
        response = await client.get("/auth/login", headers=headers, allow_redirects=False)
        assert login_failure(response) is None and response.status == 302
    finally:
        await client.close()


async def test_ipv6_clients_share_a_limit_per_64(db) -> None:
    bot = FakeBot(db, panel_config(trusted_proxy=True))
    client = await make_client(build_app(bot))
    try:
        for host in range(10):
            headers = {"X-Forwarded-For": f"2001:db8:1:2::{host + 1:x}"}
            response = await client.get("/auth/login", headers=headers, allow_redirects=False)
            assert login_failure(response) is None
        headers = {"X-Forwarded-For": "2001:db8:1:2:ffff::1"}
        response = await client.get("/auth/login", headers=headers, allow_redirects=False)
        assert login_failure(response) == "rate_limited"
        headers = {"X-Forwarded-For": "2001:db8:1:3::1"}
        response = await client.get("/auth/login", headers=headers, allow_redirects=False)
        assert login_failure(response) is None
    finally:
        await client.close()


async def test_api_rate_limit_per_address(client) -> None:
    headers = cookie(SESSION_COOKIE, "forged")
    for _ in range(300):
        assert (await client.get("/api/me", headers=headers)).status == 401
    response = await client.get("/api/me", headers=headers)
    assert response.status == 429
    assert "Retry-After" in response.headers


async def test_api_rate_limit_per_session(client, bot) -> None:
    session = await log_in(client, bot)
    other = await log_in(client, bot, ADMIN_ID)
    for _ in range(60):
        assert (await client.get("/api/status", headers=cookie(SESSION_COOKIE, session))).ok
    response = await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
    assert response.status == 429
    assert "Retry-After" in response.headers
    assert (await client.get("/api/me", headers=cookie(SESSION_COOKIE, other))).ok


# Logs


async def test_secrets_and_tokens_stay_out_of_the_logs(db, caplog, unused_tcp_port) -> None:
    """Through the server the cog starts, with the log filter and levels of setup_logging."""
    caplog.set_level(logging.DEBUG)
    caplog.handler.addFilter(SecretRedactingFilter([CLIENT_SECRET]))
    logging.getLogger("aiosqlite").setLevel(logging.INFO)
    bot = FakeBot(db, panel_config(port=unused_tcp_port))
    fake_web, bot.web = bot.web, HttpClient(["discord.com"], 1000)
    cog = Panel(bot)  # type: ignore[arg-type]
    await cog.cog_load()
    bot.web = fake_web
    base_url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        async with aiohttp.ClientSession(base_url, cookie_jar=aiohttp.DummyCookieJar()) as client:
            session = await log_in(client, bot)  # type: ignore[arg-type]
            csrf = await csrf_for(client, session)  # type: ignore[arg-type]
            await client.get("/api/me", headers=cookie(SESSION_COOKIE, session))
            await client.post("/auth/logout", headers=unsafe_headers(session, csrf), data="{}")
            bot.answer_discord(MEMBER_ID)
            query, binding = await start_login(client)  # type: ignore[arg-type]
            await callback(client, query["state"][0], binding)  # type: ignore[arg-type]
    finally:
        await cog.cog_unload()
        logging.getLogger("aiosqlite").setLevel(logging.NOTSET)
    assert any("Web panel listening" in record.getMessage() for record in caplog.records)
    assert "Panel login failed: no_access" in caplog.text
    logged = caplog.text
    for value in (CLIENT_SECRET, ACCESS_TOKEN, CODE, session, csrf):
        assert value not in logged


async def test_unexpected_errors_are_redacted_in_the_log(client, caplog) -> None:
    caplog.handler.addFilter(SecretRedactingFilter([CLIENT_SECRET]))
    await client.get("/api/test/fail")
    assert "Unhandled error" in caplog.text
    assert CLIENT_SECRET not in caplog.text


# Static files


async def test_static_files(db, tmp_path) -> None:
    static = tmp_path / "dist"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>panel</html>", encoding="utf-8")
    (static / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("do not serve", encoding="utf-8")
    bot = FakeBot(db, panel_config(static_dir=static))
    client = await make_client(build_app(bot))
    try:
        for path in ("/", "/events/3"):
            response = await client.get(path)
            assert response.status == 200
            assert await response.text() == "<html>panel</html>"
            assert "Content-Security-Policy" in response.headers
            assert response.headers["Cache-Control"] == "no-cache"
        assert await (await client.get("/assets/app.js")).text() == "console.log(1)"
        # A missing file is 404, not the page.
        for path in ("/assets/old-1a2b3c.js", "/favicon.ico"):
            response = await client.get(path)
            assert response.status == 404, path
            assert "panel" not in await response.text()
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"):
            assert "do not serve" not in await (await client.get(path)).text()
        response = await client.get("/api/nothing")
        assert response.status == 404
        assert response.content_type == "application/json"
        assert (await client.get("/auth/nothing")).status == 404
    finally:
        await client.close()


async def test_no_static_dir_means_no_frontend(client) -> None:
    response = await client.get("/")
    assert response.status == 404


# Audit log


async def test_record_change(bot, db) -> None:
    actor = bot.guild.members[ADMIN_ID]
    await record_change(
        bot,
        actor,
        "settings.update",
        "channels.news",
        before={"value": None},
        after={"value": "123", "note": f"key {CLIENT_SECRET}"},
    )
    async with db() as s:
        entry = (await s.scalars(select(PanelAudit))).one()
    assert entry.actor_id == ADMIN_ID
    assert entry.target == "channels.news"
    assert json.loads(entry.before) == {"value": None}
    assert CLIENT_SECRET not in entry.after
    assert json.loads(entry.after)["value"] == "123"
    kind = bot.modlog.send.await_args.args[0]
    kwargs = bot.modlog.send.await_args.kwargs
    assert kind is LogChannel.MOD
    assert kwargs["user"] is actor
    assert CLIENT_SECRET not in str(kwargs["fields"])


async def test_record_change_survives_a_failed_audit_write(bot, db) -> None:
    actor = bot.guild.members[ADMIN_ID]
    with patch("bot.cogs.panel.audit._store", AsyncMock(side_effect=RuntimeError("disk full"))):
        await record_change(bot, actor, "modules.update", "feeds", after={"enabled": False})
    error_post, change_post = bot.modlog.send.await_args_list
    assert error_post.args[0] is LogChannel.BOT_ERRORS
    assert change_post.args[0] is LogChannel.MOD
    audit = dict((name, value) for name, value, _ in change_post.kwargs["fields"])
    assert audit["Audit"].startswith("Not stored in panel_audit (error ")


# Server start and config


def cog_bot(panel: PanelConfig, *, secret: str | None = CLIENT_SECRET) -> SimpleNamespace:
    return SimpleNamespace(
        config=BotConfig(panel=panel),
        settings=SimpleNamespace(panel_client_secret=SecretStr(secret) if secret else None),
        web=HttpClient(["discord.com"], 1000),
    )


async def test_disabled_panel_opens_no_port() -> None:
    cog = Panel(cog_bot(PanelConfig()))  # type: ignore[arg-type]
    with (
        patch("bot.cogs.panel.cog.web.TCPSite") as site,
        patch("bot.cogs.panel.cog.web.AppRunner") as runner,
    ):
        await cog.cog_load()
    site.assert_not_called()
    runner.assert_not_called()
    assert cog.runner is None


async def test_panel_without_secret_does_not_start(caplog) -> None:
    cog = Panel(cog_bot(panel_config(), secret=None))  # type: ignore[arg-type]
    with patch("bot.cogs.panel.cog.web.TCPSite") as site:
        await cog.cog_load()
    site.assert_not_called()
    assert "PANEL_CLIENT_SECRET" in caplog.text


async def test_panel_needs_discord_on_the_allowlist() -> None:
    bot = cog_bot(panel_config())
    bot.web.allowed_domains = ("example.com",)
    assert Panel(bot).start_problem() == "discord.com is not in http.allowed_domains"  # type: ignore[arg-type]


async def test_enabled_panel_listens_and_stops(db, unused_tcp_port) -> None:
    bot = FakeBot(db, panel_config(port=unused_tcp_port))
    bot.web = cog_bot(panel_config()).web
    cog = Panel(bot)  # type: ignore[arg-type]
    await cog.cog_load()
    try:
        assert cog.runner is not None
        async with aiohttp.ClientSession() as session:
            url = f"http://127.0.0.1:{unused_tcp_port}/api/health"
            async with session.get(url) as response:
                assert response.status == 200
    finally:
        await cog.cog_unload()
    assert cog.runner is None
    await bot.web.close()


def test_config_validation() -> None:
    assert PanelConfig().enabled is False
    assert PanelConfig(public_url="https://a.ts.net/").public_url == "https://a.ts.net"
    for bad in ("http://a.ts.net", "https://a.ts.net/panel", "https://u:p@a.ts.net", "a.ts.net"):
        with pytest.raises(ValidationError):
            PanelConfig(public_url=bad)
    with pytest.raises(ValidationError):
        PanelConfig(enabled=True)
    with pytest.raises(ValidationError):
        PanelConfig(host="example.com")
    with pytest.raises(ValidationError):
        PanelConfig(client_ip_header="X-Forwarded-For\r\nX")
