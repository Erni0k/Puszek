"""Discord OAuth2 login: authorization code with PKCE (S256), scope ``identify`` only.

A login attempt is kept in memory for 10 minutes under a random ``state``. It is bound to
a short-lived cookie in the browser that started it and can be used once. The user's
access token is used for one ``/users/@me`` call and then dropped.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode

import aiohttp

from bot.core.http import HttpClient, HttpError

AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
TOKEN_URL = "https://discord.com/api/v10/oauth2/token"  # noqa: S105  # nosec B105
ME_URL = "https://discord.com/api/v10/users/@me"
SCOPE = "identify"
LOGIN_TTL_SECONDS = 600
MAX_PENDING_LOGINS = 1000


class LoginError(Exception):
    """The login cannot finish. The message is safe to show."""


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class PendingLogin:
    verifier: str
    binding_hash: str
    expires_at: float


@dataclass(frozen=True, slots=True)
class LoginStart:
    state: str
    binding: str  # goes into the pre-login cookie
    authorize_url: str


class LoginStore:
    """Login attempts waiting for the callback."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._pending: dict[str, PendingLogin] = {}

    def _prune(self) -> None:
        now = self._clock()
        for state in [s for s, login in self._pending.items() if login.expires_at <= now]:
            del self._pending[state]

    def start(self, client_id: int, redirect_uri: str) -> LoginStart:
        self._prune()
        if len(self._pending) >= MAX_PENDING_LOGINS:
            raise LoginError("Too many logins in progress. Try again in a few minutes.")
        state = secrets.token_urlsafe(32)
        binding = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        self._pending[state] = PendingLogin(
            verifier, _hash(binding), self._clock() + LOGIN_TTL_SECONDS
        )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": str(client_id),
                "scope": SCOPE,
                "state": state,
                "redirect_uri": redirect_uri,
                "code_challenge": code_challenge(verifier),
                "code_challenge_method": "S256",
            }
        )
        return LoginStart(state, binding, f"{AUTHORIZE_URL}?{query}")

    def finish(self, state: str | None, binding: str | None) -> str:
        """The PKCE verifier for ``state``. The attempt is used up even if this fails."""
        login = self._pending.pop(state, None) if state else None
        if login is None or login.expires_at <= self._clock():
            raise LoginError("The login link is invalid or expired. Start again.")
        if not binding or not hmac.compare_digest(_hash(binding), login.binding_hash):
            raise LoginError("The login was started in another browser. Start again.")
        return login.verifier

    def __len__(self) -> int:
        return len(self._pending)


async def fetch_user_id(
    web: HttpClient,
    *,
    client_id: int,
    client_secret: str,
    code: str,
    verifier: str,
    redirect_uri: str,
) -> int:
    """Exchange ``code`` for a token, read the user's ID and forget the token."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
        "client_id": str(client_id),
        "client_secret": client_secret,
    }
    try:
        response = await web.post(TOKEN_URL, data=form)
        if not response.ok:
            raise LoginError("Discord did not accept the login. Start again.")
        token = response.json().get("access_token")
        if not isinstance(token, str) or not token:
            raise LoginError("Discord did not accept the login. Start again.")
        me = await web.get(ME_URL, headers={"Authorization": f"Bearer {token}"})
        del token
        if not me.ok:
            raise LoginError("Discord did not return the account. Start again.")
        user_id = me.json().get("id")
    except (HttpError, TimeoutError, aiohttp.ClientError, ValueError, AttributeError):
        raise LoginError("Could not reach Discord. Try again later.") from None
    if not isinstance(user_id, str) or not user_id.isdigit():
        raise LoginError("Discord did not return the account. Start again.")
    return int(user_id)
