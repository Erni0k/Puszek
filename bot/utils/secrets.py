"""Detection of secrets pasted into messages: tokens, API keys and login:password pairs.

Used by automod (delete and explain) and by the logging module (redact before a message
is posted to a log channel or stored). Matching is regex based with cheap validation
to keep false positives low; a match is a hint, never proof.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SecretMatch:
    kind: str
    start: int
    end: int


# Discord bot/user tokens: base64(user id) . timestamp . HMAC
_DISCORD_TOKEN = re.compile(r"(?<![\w-])([A-Za-z\d_-]{23,28})\.[\w-]{6,7}\.[\w-]{27,40}(?![\w-])")
_AWS_ACCESS_KEY = re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}(?![A-Z0-9])")
_AWS_SECRET_KEY = re.compile(
    r"(?i)aws_?secret(?:_?access)?_?key[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])"
)
_GITHUB_TOKEN = re.compile(r"(?<![\w])(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_\w{22,255})")
# user@example.com:password (combo lists)
_EMAIL_PASSWORD = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+:[^\s:]{4,}")
# password: hunter2 / hasło=hunter2 (Polish and English labels)
_LABELLED_PASSWORD = re.compile(r"(?i)\b(?:password|passwd|pwd|has[łl]o)\s*[:=]\s*\S{4,}")
# scheme://user:password@host
_URL_CREDENTIALS = re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,15}://[^\s/:@]{1,64}:[^\s/@]{1,128}@")

# A word that is clearly a placeholder, not a password.
_PLACEHOLDERS = frozenset({"****", "*****", "******", "xxxx", "<password>", "password", "hasło"})

# Human-readable labels (bandit flags the "token" keys as passwords).
KIND_LABELS = {
    "discord_token": "a Discord token",  # nosec B105
    "aws_key": "an AWS access key",
    "github_token": "a GitHub token",  # nosec B105
    "credentials": "a login and password",
}


def _is_discord_id(segment: str) -> bool:
    """The first token segment is the base64-encoded numeric user ID."""
    padded = segment.replace("-", "+").replace("_", "/") + "=" * (-len(segment) % 4)
    try:
        decoded = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        return False
    return decoded.isdigit() and 15 <= len(decoded) <= 21


def _credential_value(text: str) -> str:
    return re.split(r"[:=]", text, maxsplit=1)[-1].strip().strip("\"'").lower()


def find_secrets(text: str) -> list[SecretMatch]:
    """Every secret-looking span in ``text``, sorted by position, without overlaps."""
    if not text:
        return []
    found: list[SecretMatch] = []
    for match in _DISCORD_TOKEN.finditer(text):
        if _is_discord_id(match.group(1)):
            found.append(SecretMatch("discord_token", match.start(), match.end()))
    for pattern in (_AWS_ACCESS_KEY, _AWS_SECRET_KEY):
        found.extend(SecretMatch("aws_key", m.start(), m.end()) for m in pattern.finditer(text))
    found.extend(
        SecretMatch("github_token", m.start(), m.end()) for m in _GITHUB_TOKEN.finditer(text)
    )
    for pattern in (_EMAIL_PASSWORD, _LABELLED_PASSWORD, _URL_CREDENTIALS):
        for m in pattern.finditer(text):
            if pattern is not _URL_CREDENTIALS and _credential_value(m.group()) in _PLACEHOLDERS:
                continue
            found.append(SecretMatch("credentials", m.start(), m.end()))

    found.sort(key=lambda s: (s.start, -s.end))
    merged: list[SecretMatch] = []
    for secret in found:
        if merged and secret.start < merged[-1].end:
            continue
        merged.append(secret)
    return merged


def secret_kinds(text: str) -> list[str]:
    """Kinds of secrets in ``text`` in order of first appearance, without repeats."""
    return list(dict.fromkeys(secret.kind for secret in find_secrets(text)))


def redact_secrets(text: str) -> str:
    """``text`` with every detected secret replaced by ``[redacted <kind>]``."""
    secrets = find_secrets(text)
    if not secrets:
        return text
    parts: list[str] = []
    last = 0
    for secret in secrets:
        parts.append(text[last : secret.start])
        parts.append(f"[redacted {secret.kind}]")
        last = secret.end
    parts.append(text[last:])
    return "".join(parts)
