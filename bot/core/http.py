"""Shared outgoing HTTP client.

Rules enforced for every request, including each redirect hop:

- HTTPS only, default port, no credentials in the URL;
- the host must be in ``http.allowed_domains`` from ``config.yaml``;
- 10 second timeout for the whole request (redirects included);
- the (decompressed) body may not exceed ``http.max_response_bytes``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import aiohttp
from multidict import CIMultiDictProxy
from yarl import URL

DEFAULT_TIMEOUT = 10.0
MAX_REDIRECTS = 5
CHUNK_SIZE = 64 * 1024
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class HttpError(Exception):
    """Base class for errors raised by :class:`HttpClient`."""


class DisallowedURLError(HttpError):
    """The URL is not HTTPS or its host is not on the allowlist."""


class ResponseTooLargeError(HttpError):
    pass


class TooManyRedirectsError(HttpError):
    pass


def normalize_host(host: str) -> str:
    return host.strip().lower().rstrip(".")


def is_host_allowed(host: str, allowed_domains: Iterable[str]) -> bool:
    """``example.com`` matches only that host; ``*.example.com`` only its subdomains."""
    host = normalize_host(host)
    if not host:
        return False
    for entry in allowed_domains:
        entry = normalize_host(entry)
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False


def check_url(url: str | URL, allowed_domains: Iterable[str]) -> URL:
    """Validate ``url`` against the HTTP rules. Raises :class:`DisallowedURLError`."""
    try:
        parsed = url if isinstance(url, URL) else URL(url)
    except (TypeError, ValueError) as exc:
        raise DisallowedURLError("Invalid URL") from exc
    if not parsed.is_absolute() or parsed.scheme != "https":
        raise DisallowedURLError("Only https:// URLs are allowed")
    if parsed.user is not None or parsed.password is not None:
        raise DisallowedURLError("Credentials in URLs are not allowed")
    if parsed.explicit_port not in (None, 443):
        raise DisallowedURLError("Only the default HTTPS port is allowed")
    if not is_host_allowed(parsed.host or "", allowed_domains):
        raise DisallowedURLError(f"Host {parsed.host!r} is not on the allowlist")
    return parsed


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    url: URL
    headers: CIMultiDictProxy[str]
    body: bytes
    charset: str | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def text(self) -> str:
        return self.body.decode(self.charset or "utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.body)


async def read_limited(response: aiohttp.ClientResponse, limit: int) -> bytes:
    """Read the body, raising :class:`ResponseTooLargeError` past ``limit`` bytes."""
    if response.content_length is not None and response.content_length > limit:
        raise ResponseTooLargeError(f"Response is larger than {limit} bytes")
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.content.iter_chunked(CHUNK_SIZE):
        total += len(chunk)
        if total > limit:
            raise ResponseTooLargeError(f"Response is larger than {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


class HttpClient:
    """One ``aiohttp`` session for the whole bot. Use via ``bot.web``."""

    def __init__(
        self,
        allowed_domains: Iterable[str],
        max_response_bytes: int,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        user_agent: str = "Puszek",
    ) -> None:
        self.allowed_domains = tuple(normalize_host(d) for d in allowed_domains)
        self.max_response_bytes = max_response_bytes
        self.timeout = timeout
        self.user_agent = user_agent
        self._session: aiohttp.ClientSession | None = None

    def check_url(self, url: str | URL) -> URL:
        return check_url(url, self.allowed_domains)

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={"User-Agent": self.user_agent},
                trust_env=False,
            )
        return self._session

    async def request(
        self,
        method: str,
        url: str | URL,
        *,
        max_bytes: int | None = None,
        **kwargs: Any,
    ) -> HttpResponse:
        """Make a request; redirects are followed manually and each hop is checked.

        Extra keyword arguments (``params``, ``headers``, ``json``, ``data``) go to
        ``aiohttp``. Raises :class:`HttpError` subclasses, ``TimeoutError`` or
        ``aiohttp.ClientError``.
        """
        for forbidden in ("allow_redirects", "proxy", "ssl", "timeout"):
            if forbidden in kwargs:
                raise TypeError(f"{forbidden} cannot be overridden")
        limit = min(max_bytes or self.max_response_bytes, self.max_response_bytes)
        target = self.check_url(url)
        session = self._get_session()
        async with asyncio.timeout(self.timeout):
            for _ in range(MAX_REDIRECTS + 1):
                async with session.request(
                    method, target, allow_redirects=False, **kwargs
                ) as response:
                    location = response.headers.get("Location")
                    if response.status in REDIRECT_STATUSES and location:
                        previous = target
                        target = self.check_url(target.join(URL(location)))
                        if target.host != previous.host:
                            # They may hold an API key meant for the first host only.
                            kwargs.pop("headers", None)
                        if response.status == 303 or (
                            response.status in (301, 302) and method.upper() == "POST"
                        ):
                            method = "GET"
                            kwargs.pop("json", None)
                            kwargs.pop("data", None)
                        kwargs.pop("params", None)
                        continue
                    body = await read_limited(response, limit)
                    return HttpResponse(
                        status=response.status,
                        url=response.url,
                        headers=response.headers,
                        body=body,
                        charset=response.charset,
                    )
        raise TooManyRedirectsError(f"More than {MAX_REDIRECTS} redirects")

    async def get(self, url: str | URL, **kwargs: Any) -> HttpResponse:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str | URL, **kwargs: Any) -> HttpResponse:
        return await self.request("POST", url, **kwargs)

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
