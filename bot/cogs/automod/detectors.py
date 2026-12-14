"""Automod detectors. Pure logic on plain values, testable without Discord.

Nothing here opens a URL: links are judged by their domain only.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections import deque
from collections.abc import Callable, Collection, Hashable, Iterable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

Clock = Callable[[], float]

# --- text helpers ------------------------------------------------------------------------

_WHITESPACE = re.compile(r"\s+")
_CUSTOM_EMOJI = re.compile(r"<a?:\w{2,32}:\d{15,21}>")
# Pictographic ranges plus regional indicators (flags) and a few common symbols.
_UNICODE_EMOJI = re.compile(
    "["
    "\U0001f1e6-\U0001f1ff"
    "\U0001f300-\U0001f5ff"
    "\U0001f600-\U0001f64f"
    "\U0001f680-\U0001f6ff"
    "\U0001f700-\U0001faff"
    "☀-➿"
    "⬀-⯿"
    "]"
)


def normalize_text(text: str) -> str:
    """Lower case, NFKC, collapsed whitespace: used to spot duplicates."""
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", text)).strip().casefold()


def count_emoji(text: str) -> int:
    """Custom emoji (``<:name:id>``) plus Unicode emoji characters."""
    custom = len(_CUSTOM_EMOJI.findall(text))
    rest = _CUSTOM_EMOJI.sub("", text)
    return custom + len(_UNICODE_EMOJI.findall(rest))


def caps_ratio(text: str) -> tuple[int, float]:
    """Number of cased letters and the share of them that are upper case.

    Mentions, custom emoji and links are ignored so they do not skew the ratio.
    """
    cleaned = _CUSTOM_EMOJI.sub("", _URL.sub("", re.sub(r"<[@#][!&]?\d+>", "", text)))
    letters = [c for c in cleaned if c.isalpha() and (c.isupper() or c.islower())]
    if not letters:
        return 0, 0.0
    upper = sum(1 for c in letters if c.isupper())
    return len(letters), upper / len(letters)


def is_caps_spam(text: str, *, min_letters: int, percent: int) -> bool:
    letters, ratio = caps_ratio(text)
    return letters >= min_letters and ratio * 100 >= percent


# --- links -------------------------------------------------------------------------------

# Explicit links (any scheme Discord renders) and bare ``domain.tld/...`` mentions.
_URL = re.compile(r"(?i)(?:https?://|\bwww\.)[^\s<>\"'`|]+")
# ASCII characters that end a host: markdown around a link sticks to it, as in
# ``[text](https://host)`` or ``**https://host**``.
_HOST_END = re.compile(r"[^\w.\-\x80-\U0010ffff]", re.ASCII)
_BARE_DOMAIN = re.compile(
    r"(?i)(?<![\w@.-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})(?![\w-]|\.[a-z0-9])"
)
_HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")
_INVITE = re.compile(
    r"(?i)(?:https?://)?(?:www\.)?"
    r"(?:discord(?:app)?\.com/[/.]*invite|discord\.gg|discord\.me|discord\.io|dsc\.gg)"
    r"\s*/[\s/.]*([A-Za-z0-9-]{2,32})"
)
# File-like bare words that are not domains ("readme.md", "main.py").
_NOT_TLDS = frozenset({"py", "md", "txt", "js", "ts", "json", "yaml", "yml", "exe", "png", "jpg"})


def normalize_domain(host: str) -> str | None:
    """Lower-case host without ``www.``, port or trailing dot, or ``None`` if invalid."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return host if _HOST_RE.fullmatch(host) else None


def link_domain(url: str) -> str | None:
    """The domain a browser would open for ``url``, or ``None`` if there is none.

    Follows browsers where they are more lenient than ``urlsplit``: a backslash is a
    slash, the host may be percent-encoded and subdomains may contain underscores.
    """
    try:
        host = urlsplit(url.replace("\\", "/")).hostname
    except ValueError:
        return None
    host = _HOST_END.split(unquote(host or ""), maxsplit=1)[0].strip("_.-")
    while host and (domain := normalize_domain(host)) is None:
        host = host.partition(".")[2]
    return domain if host else None


def extract_domains(text: str) -> set[str]:
    """Domains of links in ``text`` (explicit URLs and bare ``domain.tld`` words)."""
    domains: set[str] = set()
    for match in _URL.finditer(text):
        raw = match.group()
        if raw.lower().startswith("www."):
            raw = f"http://{raw}"
        if domain := link_domain(raw):
            domains.add(domain)
    for match in _BARE_DOMAIN.finditer(_URL.sub(" ", text)):
        domain = normalize_domain(match.group(1))
        if domain and domain.rsplit(".", 1)[-1] not in _NOT_TLDS:
            domains.add(domain)
    return domains


def has_link(text: str) -> bool:
    return bool(extract_domains(text)) or bool(extract_invites(text))


def domain_candidates(domain: str) -> list[str]:
    """``a.b.example.com`` -> itself and every parent down to ``example.com``."""
    labels = domain.split(".")
    return [".".join(labels[i:]) for i in range(len(labels) - 1)]


def matches_domain(domain: str, listed: Collection[str]) -> bool:
    """Whether ``domain`` or one of its parent domains is in ``listed``."""
    return any(candidate in listed for candidate in domain_candidates(domain))


def blocked_domains(
    text: str, blocklist: Collection[str], allowlist: Collection[str] = ()
) -> list[str]:
    """Domains in ``text`` on ``blocklist`` (subdomains included) and not allowed."""
    return sorted(
        domain
        for domain in extract_domains(text)
        if matches_domain(domain, blocklist) and not matches_domain(domain, allowlist)
    )


def parse_domain_list(body: str) -> set[str]:
    """Parse a public phishing list: plain text (one domain per line, ``#`` comments,
    hosts-file lines such as ``0.0.0.0 domain``) or JSON (a list or ``{"domains": [...]}``).
    Invalid entries are skipped.
    """
    entries: Iterable[object]
    stripped = body.lstrip()
    if stripped.startswith(("[", "{")):
        try:
            data = json.loads(stripped)
        except ValueError:
            return set()
        entries = data.get("domains", []) if isinstance(data, dict) else data
        if not isinstance(entries, list):
            return set()
    else:
        entries = (line.split("#", 1)[0].split()[-1:] for line in body.splitlines())
        entries = (parts[0] for parts in entries if parts)
    domains: set[str] = set()
    for entry in entries:
        if isinstance(entry, str) and (domain := normalize_domain(entry)) and "." in domain:
            domains.add(domain)
    return domains


def extract_invites(text: str) -> list[str]:
    """Invite codes in ``text``, in order and without repeats."""
    text = unquote(text).replace("\\", "/")
    return list(dict.fromkeys(m.group(1) for m in _INVITE.finditer(text)))


def invite_allowed(
    code: str,
    guild_id: int | None,
    *,
    home_guild_id: int,
    allowed_guilds: Collection[int],
    allowed_codes: Collection[str],
) -> bool:
    """Whether an invite may stay. ``guild_id`` is the server the invite leads to, or
    ``None`` when it could not be resolved (expired or invalid): such invites go too."""
    if code in allowed_codes:
        return True
    if guild_id is None:
        return False
    return guild_id == home_guild_id or guild_id in allowed_guilds


# --- attachments -------------------------------------------------------------------------


def blocked_attachment(filename: str, extensions: Collection[str]) -> bool:
    """Whether ``filename`` ends with a blocked extension (``"photo.jpg.exe"`` does)."""
    name = filename.strip().lower().rstrip(". ")
    return any(name.endswith(ext) for ext in extensions)


# --- rate trackers -----------------------------------------------------------------------


@dataclass(slots=True)
class SeenMessage:
    at: float
    message_id: int
    channel_id: int
    text: str


@dataclass(slots=True)
class SpamVerdict:
    reason: str
    # Messages (channel ID, message ID) of the burst, to delete them together.
    messages: list[tuple[int, int]] = field(default_factory=list)


class SpamTracker:
    """Per-user message history for rate, duplicate and cross-channel checks.

    One tracker keeps the last ``horizon`` seconds of messages per user; each check
    looks at its own window inside that.
    """

    def __init__(self, clock: Clock = time.monotonic, horizon: float = 600) -> None:
        self.clock = clock
        self.horizon = horizon
        self._history: dict[Hashable, deque[SeenMessage]] = {}

    def add(self, user_id: Hashable, message_id: int, channel_id: int, text: str) -> None:
        now = self.clock()
        history = self._history.setdefault(user_id, deque(maxlen=200))
        history.append(SeenMessage(now, message_id, channel_id, normalize_text(text)))
        self._prune(history, now)
        if len(self._history) > 5000:
            self.cleanup()

    def _prune(self, history: deque[SeenMessage], now: float) -> None:
        while history and now - history[0].at > self.horizon:
            history.popleft()

    def recent(self, user_id: Hashable, window: float) -> list[SeenMessage]:
        now = self.clock()
        return [m for m in self._history.get(user_id, ()) if now - m.at <= window]

    def forget(self, user_id: Hashable) -> None:
        self._history.pop(user_id, None)

    def cleanup(self) -> None:
        now = self.clock()
        for key in list(self._history):
            history = self._history[key]
            self._prune(history, now)
            if not history:
                del self._history[key]

    def check_rate(self, user_id: Hashable, *, limit: int, window: float) -> SpamVerdict | None:
        """More than ``limit`` messages within ``window`` seconds."""
        recent = self.recent(user_id, window)
        if len(recent) <= limit:
            return None
        return SpamVerdict(
            f"{len(recent)} messages in {window:g} s",
            [(m.channel_id, m.message_id) for m in recent],
        )

    def check_duplicates(
        self, user_id: Hashable, *, count: int, window: float
    ) -> SpamVerdict | None:
        """The latest text repeated at least ``count`` times within ``window`` seconds."""
        recent = self.recent(user_id, window)
        if not recent or not recent[-1].text:
            return None
        latest = recent[-1].text
        same = [m for m in recent if m.text == latest]
        if len(same) < count:
            return None
        return SpamVerdict(
            f"same message {len(same)} times in {window:g} s",
            [(m.channel_id, m.message_id) for m in same],
        )

    def check_cross_channel(
        self, user_id: Hashable, *, channels: int, window: float
    ) -> SpamVerdict | None:
        """The latest text (expected to contain a link) posted in at least ``channels``
        different channels within ``window`` seconds: typical of compromised accounts."""
        recent = self.recent(user_id, window)
        if not recent or not recent[-1].text:
            return None
        latest = recent[-1].text
        same = [m for m in recent if m.text == latest]
        distinct = {m.channel_id for m in same}
        if len(distinct) < channels:
            return None
        return SpamVerdict(
            f"same link message in {len(distinct)} channels in {window:g} s",
            [(m.channel_id, m.message_id) for m in same],
        )


class RecentActions:
    """Remembers keys acted on recently, so one burst is punished only once."""

    def __init__(self, ttl: float, clock: Clock = time.monotonic) -> None:
        self.ttl = ttl
        self.clock = clock
        self._seen: dict[Hashable, float] = {}

    def check_and_mark(self, key: Hashable) -> bool:
        """``True`` the first time within ``ttl``; ``False`` while still marked."""
        now = self.clock()
        if len(self._seen) > 5000:
            self._seen = {k: t for k, t in self._seen.items() if now - t < self.ttl}
        seen = self._seen.get(key)
        if seen is not None and now - seen < self.ttl:
            return False
        self._seen[key] = now
        return True
