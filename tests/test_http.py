from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import MagicMock

import pytest
from multidict import CIMultiDict, CIMultiDictProxy
from pydantic import ValidationError

from bot.config import HttpConfig
from bot.core.http import (
    DisallowedURLError,
    HttpClient,
    ResponseTooLargeError,
    TooManyRedirectsError,
    check_url,
    is_host_allowed,
    read_limited,
)

ALLOWED = ("example.com", "*.feeds.org")


@pytest.mark.parametrize(
    ("host", "allowed"),
    [
        ("example.com", True),
        ("EXAMPLE.com.", True),
        ("api.example.com", False),  # exact entry does not cover subdomains
        ("example.com.evil.net", False),
        ("evilexample.com", False),
        ("a.feeds.org", True),
        ("a.b.feeds.org", True),
        ("feeds.org", False),  # wildcard covers subdomains only
        ("evilfeeds.org", False),
        ("", False),
    ],
)
def test_is_host_allowed(host: str, allowed: bool) -> None:
    assert is_host_allowed(host, ALLOWED) is allowed


def test_check_url_accepts_https_allowed_host() -> None:
    url = check_url("https://example.com/path?q=1", ALLOWED)
    assert url.host == "example.com"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/",  # not HTTPS
        "ftp://example.com/",
        "//example.com/",
        "/relative",
        "https://other.com/",
        "https://user:pass@example.com/",
        "https://example.com:8443/",
        "https://example.com@evil.net/",
        "https://127.0.0.1/",
        "not a url",
    ],
)
def test_check_url_rejects(url: str) -> None:
    with pytest.raises(DisallowedURLError):
        check_url(url, ALLOWED)


def test_empty_allowlist_rejects_everything() -> None:
    with pytest.raises(DisallowedURLError):
        check_url("https://example.com/", ())


def test_config_validates_domains() -> None:
    assert HttpConfig(allowed_domains=["Example.COM"]).allowed_domains == ["example.com"]
    for bad in ["https://example.com", "exa mple.com", "*.com", "example.com/path", "*"]:
        with pytest.raises(ValidationError):
            HttpConfig(allowed_domains=[bad])


class FakeContent:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    async def iter_chunked(self, _size: int):
        for chunk in self.chunks:
            yield chunk


def fake_response(
    status: int = 200,
    chunks: list[bytes] | None = None,
    *,
    headers: dict[str, str] | None = None,
    content_length: int | None = None,
) -> MagicMock:
    response = MagicMock()
    response.status = status
    response.headers = CIMultiDictProxy(CIMultiDict(headers or {}))
    response.content = FakeContent(chunks or [])
    response.content_length = content_length
    response.charset = "utf-8"
    return response


async def test_read_limited_within_limit() -> None:
    assert await read_limited(fake_response(chunks=[b"ab", b"cd"]), 4) == b"abcd"


async def test_read_limited_rejects_large_stream() -> None:
    with pytest.raises(ResponseTooLargeError):
        await read_limited(fake_response(chunks=[b"abc", b"de"]), 4)


async def test_read_limited_rejects_large_content_length() -> None:
    with pytest.raises(ResponseTooLargeError):
        await read_limited(fake_response(content_length=10_000), 100)


class FakeSession:
    def __init__(self, responses: list[MagicMock]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, dict]] = []

    @asynccontextmanager
    async def _ctx(self, response):
        yield response

    def request(self, method, url, **kwargs):
        self.calls.append((method, str(url), kwargs))
        response = self.responses.pop(0)
        response.url = url
        return self._ctx(response)


def make_client(
    responses: list[MagicMock], max_bytes: int = 1000
) -> tuple[HttpClient, FakeSession]:
    client = HttpClient(ALLOWED, max_bytes)
    session = FakeSession(responses)
    client._get_session = lambda: session  # type: ignore[method-assign]
    return client, session


async def test_request_to_other_domain_raises_before_network() -> None:
    client, session = make_client([])
    with pytest.raises(DisallowedURLError):
        await client.get("https://evil.net/")
    assert session.calls == []


async def test_get_returns_body_and_disables_auto_redirects() -> None:
    client, session = make_client([fake_response(chunks=[b'{"ok": true}'])])
    response = await client.get("https://example.com/api")
    assert response.ok
    assert response.json() == {"ok": True}
    assert session.calls[0][2]["allow_redirects"] is False


async def test_redirect_within_allowlist_is_followed() -> None:
    client, session = make_client(
        [
            fake_response(302, headers={"Location": "https://a.feeds.org/x"}),
            fake_response(chunks=[b"done"]),
        ]
    )
    response = await client.get("https://example.com/")
    assert response.text() == "done"
    assert session.calls[1][1] == "https://a.feeds.org/x"


@pytest.mark.parametrize("location", ["https://evil.net/", "http://example.com/"])
async def test_redirect_outside_allowlist_raises(location: str) -> None:
    client, session = make_client([fake_response(301, headers={"Location": location})])
    with pytest.raises(DisallowedURLError):
        await client.get("https://example.com/")
    assert len(session.calls) == 1


async def test_too_many_redirects() -> None:
    loop = [fake_response(302, headers={"Location": "/again"}) for _ in range(10)]
    client, _ = make_client(loop)
    with pytest.raises(TooManyRedirectsError):
        await client.get("https://example.com/")


async def test_response_size_limit_applies() -> None:
    client, _ = make_client([fake_response(chunks=[b"x" * 600, b"x" * 600])])
    with pytest.raises(ResponseTooLargeError):
        await client.get("https://example.com/")


async def test_cannot_override_safety_options() -> None:
    client, _ = make_client([])
    for option in ("allow_redirects", "proxy", "ssl", "timeout"):
        with pytest.raises(TypeError):
            await client.get("https://example.com/", **{option: None})


def test_session_has_10s_timeout() -> None:
    client = HttpClient(ALLOWED, 1000)
    assert client.timeout == 10


async def test_headers_are_not_sent_to_another_host() -> None:
    client, session = make_client(
        [
            fake_response(302, headers={"Location": "/v2"}),
            fake_response(302, headers={"Location": "https://a.feeds.org/x"}),
            fake_response(chunks=[b"done"]),
        ]
    )
    await client.get("https://example.com/", headers={"apiKey": "k"})
    assert ["headers" in call[2] for call in session.calls] == [True, True, False]
