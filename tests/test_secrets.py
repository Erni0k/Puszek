"""Secret detection on synthetic values.

Fake secrets are assembled at runtime so that no complete token appears in the source
(gitleaks scans the repository).
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bot.cogs.logging import formatting as fmt
from bot.utils.secrets import find_secrets, redact_secrets, secret_kinds


def discord_token(user_id: str = "123456789012345678") -> str:
    first = base64.b64encode(user_id.encode()).decode().rstrip("=")
    return first + "." + "Gx1y2z" + "." + "q" * 15 + "W" * 15


def aws_key() -> str:
    return "AKIA" + "Q" * 8 + "7" * 8


def github_token() -> str:
    return "ghp" + "_" + "a1" * 18


def github_pat() -> str:
    return "github" + "_pat_" + "B2" * 15


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (f"my token is {discord_token()} lol", "discord_token"),
        (f"key={aws_key()}", "aws_key"),
        ("aws_secret_access_key = " + "s" * 20 + "/" + "S" * 19, "aws_key"),
        (f"export GH={github_token()}", "github_token"),
        (github_pat(), "github_token"),
        ("jan.kowalski@example.com:Summer2026!", "credentials"),
        ("login: jan password: hunter22", "credentials"),
        ("hasło=Tajne123", "credentials"),
        ("https://admin:pa55word@db.internal/", "credentials"),
    ],
)
def test_detects_secrets(text: str, kind: str) -> None:
    assert secret_kinds(text) == [kind]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hello everyone, the meeting is at 18:00",
        "see https://example.com/path?a=1 and mail me at jan@example.com",
        "password: ****",
        "the password: is required",
        "version 1.2.3 of abc.defghijklmnopqrstuvwxyzABC.def",
        "AKIA is not a key on its own",
        "ghp_short",
        # Looks like a token but the first part is not a base64 user ID.
        "abcdefghijklmnopqrstuvwx" + ".Gx1y2z." + "q" * 30,
    ],
)
def test_no_false_positives(text: str) -> None:
    assert find_secrets(text) == []


def test_multiple_secrets_in_order() -> None:
    text = f"{aws_key()} and {github_token()} and {aws_key()}"
    assert secret_kinds(text) == ["aws_key", "github_token"]
    assert len(find_secrets(text)) == 3


def test_redact_replaces_only_secrets() -> None:
    token = discord_token()
    text = f"before {token} after"
    redacted = redact_secrets(text)
    assert token not in redacted
    assert redacted == "before [redacted discord_token] after"
    assert redact_secrets("nothing here") == "nothing here"


def test_logging_redacts_deleted_message() -> None:
    author = MagicMock(id=5)
    author.__str__.return_value = "user"
    message = SimpleNamespace(
        content=f"oops {aws_key()}",
        author=author,
        channel=SimpleNamespace(id=6, mention="<#6>"),
        attachments=[],
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    entry = fmt.message_delete_entry(message)  # type: ignore[arg-type]
    assert aws_key() not in str(entry.description)
    assert "[redacted aws_key]" in str(entry.description)
    assert aws_key() not in fmt.transcript_line(message)  # type: ignore[arg-type]
