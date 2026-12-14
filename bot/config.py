"""Configuration loading and validation.

Secrets and deployment settings come from the environment (or a local ``.env``
file) via pydantic-settings. Server layout (channels, roles, thresholds) comes
from a YAML file, validated with pydantic models.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from bot.core.http import DisallowedURLError, check_url

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Environment-based settings. Never log or display ``discord_token``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    discord_token: SecretStr
    guild_id: PositiveInt
    database_url: str = "sqlite+aiosqlite:///data/puszek.db"
    log_level: LogLevel = "INFO"
    config_path: Path = Path("config.yaml")
    # Secret salt for hashing the authors of anonymous ticket reports. Without it
    # anonymous reports are off.
    ticket_hash_salt: SecretStr | None = None
    # NVD API key for /cve: raises the lookup limit from 5 to 50 requests per 30 s.
    nvd_api_key: SecretStr | None = None
    # Pinged every minute while the bot is connected to Discord (Healthchecks.io, Uptime
    # Kuma push monitor or similar); the service alerts when the pings stop.
    heartbeat_url: SecretStr | None = None

    @field_validator("discord_token")
    @classmethod
    def _token_not_blank(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("ticket_hash_salt")
    @classmethod
    def _salt_long_enough(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value().strip():
            return None
        if len(value.get_secret_value()) < 32:
            raise ValueError("must have at least 32 characters")
        return value

    @field_validator("nvd_api_key")
    @classmethod
    def _blank_key_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value().strip():
            return None
        return value

    @field_validator("heartbeat_url")
    @classmethod
    def _https_heartbeat(cls, value: SecretStr | None) -> SecretStr | None:
        url = value.get_secret_value().strip() if value is not None else ""
        if not url:
            return None
        # The same rules the HTTP client applies, with the URL's own host allowed.
        try:
            check_url(url, [urlsplit(url).hostname or ""])
        except DisallowedURLError:
            raise ValueError("must be an https:// URL without credentials or a port") from None
        return SecretStr(url)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    def secret_values(self) -> list[str]:
        """Values that must never appear in logs or messages."""
        optional = (self.ticket_hash_salt, self.nvd_api_key, self.heartbeat_url)
        return [self.discord_token.get_secret_value()] + [
            secret.get_secret_value() for secret in optional if secret is not None
        ]

    def heartbeat_hosts(self) -> list[str]:
        """Host of ``heartbeat_url``, added to the HTTP allowlist."""
        if self.heartbeat_url is None:
            return []
        return [urlsplit(self.heartbeat_url.get_secret_value()).hostname or ""]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# Old channel keys that were renamed; still accepted so existing configs stay valid.
_LEGACY_CHANNEL_KEYS = {"audit_log": "server_log", "bot_log": "bot_errors"}


class ChannelsConfig(_Strict):
    """Channel IDs. ``None`` means the feature using the channel is inactive."""

    welcome: PositiveInt | None = None
    rules: PositiveInt | None = None
    announcements: PositiveInt | None = None
    mod_log: PositiveInt | None = None
    message_log: PositiveInt | None = None
    member_log: PositiveInt | None = None
    server_log: PositiveInt | None = None
    bot_errors: PositiveInt | None = None
    # Anti-raid and anti-nuke alerts for the board (falls back to mod_log)
    alerts: PositiveInt | None = None
    # Event announcements with the sign-up button (falls back to announcements)
    events: PositiveInt | None = None
    # Security news from the RSS feeds in feeds.rss
    news: PositiveInt | None = None
    # New entries of the CISA Known Exploited Vulnerabilities catalog
    cve_alerts: PositiveInt | None = None
    # Suggestions posted with /suggest
    suggestions: PositiveInt | None = None
    # Copies of messages that reached starboard.threshold stars
    starboard: PositiveInt | None = None

    @model_validator(mode="before")
    @classmethod
    def _rename_legacy_keys(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for old, new in _LEGACY_CHANNEL_KEYS.items():
            if old in data:
                value = data.pop(old)
                data.setdefault(new, value)
        return data


class RolesConfig(_Strict):
    """Role IDs used for permission checks."""

    board: list[PositiveInt] = Field(default_factory=list)
    moderators: list[PositiveInt] = Field(default_factory=list)
    member: PositiveInt | None = None
    # Given to accounts younger than ``onboarding.quarantine_days`` until they are old enough
    newcomer: PositiveInt | None = None


class ThresholdsConfig(_Strict):
    """Numeric limits used by moderation features."""

    raid_join_count: PositiveInt = 10
    raid_join_window_seconds: PositiveInt = 60
    spam_message_count: PositiveInt = 6
    spam_window_seconds: PositiveInt = 8
    max_mentions_per_message: PositiveInt = 5

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_keys(cls, data: Any) -> Any:
        # Replaced by ``moderation.escalation``; still accepted so old configs stay valid.
        if isinstance(data, dict) and "warns_before_timeout" in data:
            data = {k: v for k, v in data.items() if k != "warns_before_timeout"}
        return data


class MessagesConfig(_Strict):
    """Texts the bot posts. Editable at runtime with ``/config set``."""

    welcome: str = Field(default="Welcome to the server, {member}!", min_length=1, max_length=1000)


class CooldownsConfig(_Strict):
    """Per-user rate limits: at most ``*_rate`` uses per ``*_per_seconds``."""

    command_rate: PositiveInt = 5
    command_per_seconds: PositiveInt = 10
    button_rate: PositiveInt = 5
    button_per_seconds: PositiveInt = 5
    # Extra limit for toggling roles on role panels
    role_toggle_rate: PositiveInt = 3
    role_toggle_per_seconds: PositiveInt = 10


DEFAULT_ALLOWED_DOMAINS = (
    "raw.githubusercontent.com",  # automod phishing domain list
    "www.cisa.gov",  # CISA KEV catalog
    "services.nvd.nist.gov",  # /cve lookups
    # Default RSS feeds (FeedsConfig.rss)
    "sekurak.pl",
    "feeds.feedburner.com",
    "cert.pl",
    "www.bleepingcomputer.com",
)

_DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class HttpConfig(_Strict):
    """Outgoing HTTP. Only HTTPS requests to ``allowed_domains`` are made.

    An entry matches that exact host; ``*.example.com`` matches subdomains only.
    """

    allowed_domains: list[str] = Field(default_factory=lambda: list(DEFAULT_ALLOWED_DOMAINS))
    # The CISA KEV catalog alone is about 2 MB
    max_response_bytes: PositiveInt = 8_000_000

    @field_validator("allowed_domains")
    @classmethod
    def _valid_domains(cls, value: list[str]) -> list[str]:
        cleaned = [d.strip().lower().rstrip(".") for d in value]
        for domain in cleaned:
            if not _DOMAIN_RE.fullmatch(domain):
                raise ValueError(f"invalid domain: {domain!r}")
        return cleaned


class LoggingConfig(_Strict):
    """Logging module: what to skip and how long stored events are kept."""

    ignore_bots: bool = True
    ignored_channels: list[PositiveInt] = Field(default_factory=list)
    retention_days: PositiveInt = 90


# Discord limits: timeouts last at most 28 days.
MAX_TIMEOUT_MINUTES = 28 * 24 * 60


class EscalationStep(_Strict):
    """Action taken automatically once a member has ``warns`` warnings in the window."""

    warns: PositiveInt
    action: Literal["timeout", "kick", "ban"]
    # Timeout length (required for timeouts) or ban length (empty means permanent).
    duration_minutes: PositiveInt | None = None

    @model_validator(mode="after")
    def _check_duration(self) -> EscalationStep:
        if self.action == "timeout":
            if self.duration_minutes is None:
                raise ValueError("a timeout step needs duration_minutes")
            if self.duration_minutes > MAX_TIMEOUT_MINUTES:
                raise ValueError(f"timeouts last at most {MAX_TIMEOUT_MINUTES} minutes")
        if self.action == "kick" and self.duration_minutes is not None:
            raise ValueError("a kick step takes no duration_minutes")
        return self


def _default_escalation() -> list[EscalationStep]:
    return [
        EscalationStep(warns=3, action="timeout", duration_minutes=60),
        EscalationStep(warns=5, action="kick"),
    ]


class ModerationConfig(_Strict):
    """Moderation module: warning escalation and the text sent to punished members."""

    escalation_window_days: PositiveInt = 30
    escalation: list[EscalationStep] = Field(default_factory=_default_escalation)
    appeal_message: str = Field(
        default=(
            "If you think this was a mistake, you can appeal by opening a ticket on the "
            "server, or by contacting a board member if you cannot access it."
        ),
        min_length=1,
        max_length=1000,
    )

    @field_validator("escalation")
    @classmethod
    def _unique_sorted_steps(cls, value: list[EscalationStep]) -> list[EscalationStep]:
        counts = [step.warns for step in value]
        if len(counts) != len(set(counts)):
            raise ValueError("each escalation step needs a different warns value")
        return sorted(value, key=lambda step: step.warns)


# Discord limits for modals: at most 5 components, label text up to 45 characters.
MAX_SURVEY_QUESTIONS = 5


class SurveyOption(_Strict):
    """One answer of a survey question and the role it gives."""

    label: str = Field(min_length=1, max_length=100)
    role: PositiveInt
    description: str | None = Field(default=None, max_length=100)


class SurveyQuestion(_Strict):
    """A select menu in the onboarding form. The chosen option's role is assigned and
    the roles of the other options of this question are removed."""

    label: str = Field(min_length=1, max_length=45)
    description: str | None = Field(default=None, max_length=100)
    required: bool = True
    options: list[SurveyOption] = Field(min_length=1, max_length=25)

    @field_validator("options")
    @classmethod
    def _unique_roles(cls, value: list[SurveyOption]) -> list[SurveyOption]:
        roles = [option.role for option in value]
        if len(roles) != len(set(roles)):
            raise ValueError("each option of a question needs a different role")
        return value


_DEFAULT_RULES = (
    "1. Be respectful.\n"
    "2. No spam or advertising.\n"
    "3. Only test systems you are allowed to test.\n"
    "4. Follow the Discord Terms of Service."
)


class OnboardingConfig(_Strict):
    """Onboarding module: rules, the form after accepting them and quarantine."""

    # Accounts younger than this many days get ``roles.newcomer``; 0 turns it off
    quarantine_days: int = Field(default=7, ge=0, le=365)
    rules_title: str = Field(default="Server rules", min_length=1, max_length=256)
    rules_text: str = Field(default=_DEFAULT_RULES, min_length=1, max_length=4000)
    accept_label: str = Field(default="I accept", min_length=1, max_length=80)
    survey_title: str = Field(default="Tell us about yourself", min_length=1, max_length=45)
    survey: list[SurveyQuestion] = Field(default_factory=list, max_length=MAX_SURVEY_QUESTIONS)


DEFAULT_BLOCKED_EXTENSIONS = (".exe", ".scr", ".bat", ".ps1", ".vbs", ".js", ".msi", ".lnk")

# Discord limits for AutoMod rules.
MAX_AUTOMOD_KEYWORDS = 1000
MAX_AUTOMOD_ALLOW_LIST = 100
MAX_AUTOMOD_EXEMPT_ROLES = 20
MAX_AUTOMOD_EXEMPT_CHANNELS = 50


def _clean_domains(value: list[str]) -> list[str]:
    cleaned = [d.strip().lower().rstrip(".") for d in value]
    for domain in cleaned:
        if not _DOMAIN_RE.fullmatch(domain) or domain.startswith("*."):
            raise ValueError(f"invalid domain: {domain!r}")
    return cleaned


class NativeAutomodConfig(_Strict):
    """Rules of Discord's built-in AutoMod that the bot creates and keeps in sync."""

    # Off by default: syncing needs the Manage Server permission.
    enabled: bool = False
    # Messages with these words or phrases are blocked (Discord wildcard syntax: *word*)
    blocked_words: list[str] = Field(default_factory=list, max_length=MAX_AUTOMOD_KEYWORDS)
    # Words never blocked by the word rule (e.g. "assassin" when blocking "ass")
    allowed_words: list[str] = Field(default_factory=list, max_length=MAX_AUTOMOD_ALLOW_LIST)
    # Discord's word lists: profanity, sexual_content, slurs
    presets: list[Literal["profanity", "sexual_content", "slurs"]] = Field(default_factory=list)
    # Mention limit comes from thresholds.max_mentions_per_message
    mention_spam: bool = True
    mention_raid_protection: bool = True
    # Discord's own spam classifier
    spam: bool = True

    @field_validator("blocked_words", "allowed_words")
    @classmethod
    def _valid_words(cls, value: list[str]) -> list[str]:
        cleaned = [word.strip() for word in value]
        for word in cleaned:
            if not word or len(word) > 60:
                raise ValueError("words must have 1 to 60 characters")
        return cleaned


class AutomodConfig(_Strict):
    """Automod module. The message rate limit (``thresholds.spam_*``) is editable with
    ``/config``; everything here only in ``config.yaml``."""

    native: NativeAutomodConfig = Field(default_factory=NativeAutomodConfig)
    # Channel or category IDs where automod does nothing (threads follow their channel)
    exempt_channels: list[PositiveInt] = Field(default_factory=list)
    # Same text (case and spacing ignored) this many times within the window
    duplicate_count: int = Field(default=3, ge=2, le=50)
    duplicate_window_seconds: int = Field(default=30, ge=1, le=3600)
    # Custom and Unicode emoji in one message
    max_emoji: int = Field(default=15, ge=1, le=500)
    # Share of upper-case letters, checked only for messages with at least caps_min_letters
    caps_percent: int = Field(default=70, ge=1, le=100)
    caps_min_letters: int = Field(default=15, ge=1, le=2000)
    # Emoji or caps messages are deleted; this many of them within 10 minutes also give a
    # timeout (1 = time out on the first one)
    strikes_before_timeout: int = Field(default=2, ge=1, le=20)
    # Timeout for rate, duplicate, emoji and caps spam
    spam_timeout_minutes: int = Field(default=10, ge=1, le=MAX_TIMEOUT_MINUTES)
    # Phishing domains: refreshed from this public list (host must be in http.allowed_domains)
    phishing_list_url: str | None = (
        "https://raw.githubusercontent.com/nikolaischunk/discord-phishing-links/main/txt/"
        "domain-list.txt"
    )
    phishing_refresh_hours: int = Field(default=6, ge=1, le=168)
    phishing_timeout_minutes: int = Field(default=60, ge=1, le=MAX_TIMEOUT_MINUTES)
    # Always blocked / never blocked, in addition to the list (subdomains included)
    blocked_domains: list[str] = Field(default_factory=list)
    allowed_domains: list[str] = Field(default_factory=list)
    # Invites to other servers are deleted unless the server or the code is listed here.
    # Invites to this server are always allowed.
    block_invites: bool = True
    allowed_invite_guilds: list[PositiveInt] = Field(default_factory=list)
    allowed_invite_codes: list[str] = Field(default_factory=list)
    # Compromised accounts: the same message with a link in this many channels in the window
    compromised_channel_count: int = Field(default=3, ge=2, le=50)
    compromised_window_seconds: int = Field(default=10, ge=1, le=600)
    compromised_timeout_minutes: int = Field(default=60, ge=1, le=MAX_TIMEOUT_MINUTES)
    # Attachments with these extensions are deleted outside attachment_channels
    blocked_extensions: list[str] = Field(default_factory=lambda: list(DEFAULT_BLOCKED_EXTENSIONS))
    attachment_channels: list[PositiveInt] = Field(default_factory=list)
    # Delete messages with tokens, keys or login:password pairs and explain why in a DM
    detect_secrets: bool = True

    @field_validator("blocked_domains", "allowed_domains")
    @classmethod
    def _valid_domains(cls, value: list[str]) -> list[str]:
        return _clean_domains(value)

    @field_validator("blocked_extensions")
    @classmethod
    def _valid_extensions(cls, value: list[str]) -> list[str]:
        cleaned = []
        for ext in value:
            ext = ext.strip().lower()
            ext = ext if ext.startswith(".") else f".{ext}"
            if not re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
                raise ValueError(f"invalid extension: {ext!r}")
            cleaned.append(ext)
        return cleaned

    @field_validator("allowed_invite_codes")
    @classmethod
    def _valid_codes(cls, value: list[str]) -> list[str]:
        for code in value:
            if not re.fullmatch(r"[A-Za-z0-9-]{2,32}", code):
                raise ValueError(f"invalid invite code: {code!r}")
        return value

    @field_validator("phishing_list_url")
    @classmethod
    def _https_url(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith("https://"):
            raise ValueError("must be an https:// URL")
        return value


class AntiraidConfig(_Strict):
    """Anti-raid and anti-nuke. Join spike limits are ``thresholds.raid_join_*``."""

    # Lock the server (moderation lockdown) when a join spike is detected
    auto_lockdown: bool = True
    # Ping roles.board in alerts
    ping_board: bool = True
    # Destructive actions (channel or role deletion, bans) per person in the window
    nuke_action_limit: int = Field(default=5, ge=1, le=100)
    nuke_window_seconds: int = Field(default=60, ge=1, le=3600)
    # User and bot IDs never limited by anti-nuke. The owner and Puszek always are.
    trusted_ids: list[PositiveInt] = Field(default_factory=list)
    # Daily backups of channels, roles and permissions
    backup_dir: Path = Path("data/backups")
    backup_keep: int = Field(default=14, ge=1, le=365)
    backup_hour_utc: int = Field(default=3, ge=0, le=23)


class TicketsConfig(_Strict):
    """Tickets module. Tickets are private threads in ``parent_channel`` (mode
    ``thread``) or channels in ``category`` (mode ``channel``), visible to the author
    and ``roles.board``."""

    mode: Literal["thread", "channel"] = "thread"
    # Posted by /tickets panel post above the buttons
    panel_title: str = Field(default="Contact the board", min_length=1, max_length=256)
    panel_text: str = Field(
        default=(
            "Pick a category to open a private ticket that only you and the board can see. "
            "To report a violation without your name, use **Report anonymously**."
        ),
        min_length=1,
        max_length=4000,
    )
    # Text channel the private threads are created in (mode "thread")
    parent_channel: PositiveInt | None = None
    # Category the ticket channels are created in (mode "channel")
    category: PositiveInt | None = None
    # Transcripts of closed tickets are posted here as .txt files
    archive_channel: PositiveInt | None = None
    # Anonymous violation reports are posted here (board only)
    reports_channel: PositiveInt | None = None
    # Tickets one person can open within the window, closed ones included
    open_limit: int = Field(default=5, ge=1, le=100)
    open_window_hours: int = Field(default=24, ge=1, le=720)
    # Anonymous reports per person within the window
    anonymous_limit: int = Field(default=3, ge=1, le=50)
    anonymous_window_hours: int = Field(default=24, ge=1, le=720)
    # Messages included in a transcript (the oldest ones)
    transcript_message_limit: int = Field(default=2000, ge=10, le=10_000)
    # Transcripts of tickets closed longer ago than this are deleted from the database
    transcript_retention_days: int = Field(default=365, ge=1, le=3650)


def _check_https_url(value: str) -> str:
    if not re.fullmatch(r"https://[^\s<>()\[\]]+", value):
        raise ValueError("must be an https:// URL without spaces or brackets")
    return value


class FeedSource(_Strict):
    """One RSS or Atom feed. Its host must be in ``http.allowed_domains``."""

    name: str = Field(min_length=1, max_length=64)
    url: str

    @field_validator("url")
    @classmethod
    def _valid_url(cls, value: str) -> str:
        return _check_https_url(value)


DEFAULT_KEV_URL = (
    "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
)


def _default_feeds() -> list[FeedSource]:
    return [
        FeedSource(name="Sekurak", url="https://sekurak.pl/feed/"),
        FeedSource(name="Niebezpiecznik", url="https://feeds.feedburner.com/niebezpiecznik/"),
        FeedSource(name="CERT Polska", url="https://cert.pl/rss.xml"),
        FeedSource(name="The Hacker News", url="https://feeds.feedburner.com/TheHackersNews"),
        FeedSource(name="BleepingComputer", url="https://www.bleepingcomputer.com/feed/"),
    ]


class FeedsConfig(_Strict):
    """Feeds module: RSS news to ``channels.news`` and CISA KEV to ``channels.cve_alerts``."""

    rss: list[FeedSource] = Field(default_factory=_default_feeds, max_length=50)
    rss_interval_minutes: int = Field(default=30, ge=5, le=1440)
    # New entries posted per feed and check; the rest wait for the next check
    max_entries_per_feed: int = Field(default=5, ge=1, le=20)
    kev_url: str | None = DEFAULT_KEV_URL
    kev_interval_hours: int = Field(default=6, ge=1, le=168)
    # New KEV entries posted per check; the rest wait for the next check
    max_kev_per_check: int = Field(default=10, ge=1, le=50)
    # /cve answers are cached this long
    cve_cache_hours: int = Field(default=24, ge=1, le=168)
    # Keywords one member can subscribe to with /cve-alerts subscribe
    max_subscriptions_per_user: int = Field(default=10, ge=1, le=50)

    @field_validator("rss")
    @classmethod
    def _unique_names(cls, value: list[FeedSource]) -> list[FeedSource]:
        names = [source.name.casefold() for source in value]
        if len(names) != len(set(names)):
            raise ValueError("each feed needs a different name")
        return value

    @field_validator("kev_url")
    @classmethod
    def _valid_kev_url(cls, value: str | None) -> str | None:
        return None if value is None else _check_https_url(value)


class ResourceLink(_Strict):
    title: str = Field(min_length=1, max_length=100)
    url: str
    description: str | None = Field(default=None, max_length=200)

    @field_validator("url")
    @classmethod
    def _valid_url(cls, value: str) -> str:
        return _check_https_url(value)


class ResourceCategory(_Strict):
    name: str = Field(min_length=1, max_length=50)
    links: list[ResourceLink] = Field(min_length=1, max_length=20)


def _default_resources() -> list[ResourceCategory]:
    return [
        ResourceCategory(
            name="Web",
            links=[
                ResourceLink(
                    title="PortSwigger Web Security Academy",
                    url="https://portswigger.net/web-security",
                    description="Free web security labs",
                ),
                ResourceLink(title="OWASP Top 10", url="https://owasp.org/www-project-top-ten/"),
            ],
        ),
        ResourceCategory(
            name="CTF",
            links=[
                ResourceLink(
                    title="picoCTF",
                    url="https://picoctf.org/",
                    description="Beginner-friendly CTF practice",
                ),
                ResourceLink(title="CTFtime", url="https://ctftime.org/"),
            ],
        ),
    ]


class KnowledgeConfig(_Strict):
    """Knowledge module: link lists shown by ``/resources``. Tags live in the database."""

    resources: list[ResourceCategory] = Field(default_factory=_default_resources, max_length=25)

    @field_validator("resources")
    @classmethod
    def _unique_names(cls, value: list[ResourceCategory]) -> list[ResourceCategory]:
        names = [category.name.casefold() for category in value]
        if len(names) != len(set(names)):
            raise ValueError("each resource category needs a different name")
        return value


class StarboardConfig(_Strict):
    """Starboard module. The channel is ``channels.starboard``."""

    # Stars from other members needed to reach the starboard (editable with /config)
    threshold: int = Field(default=3, ge=1, le=100)
    # The reaction that counts as a star (a Unicode emoji or <:name:id>)
    emoji: str = Field(default="⭐", min_length=1, max_length=64)
    # Channel or category IDs whose messages never reach the starboard
    ignored_channels: list[PositiveInt] = Field(default_factory=list)


class BotConfig(_Strict):
    """Server layout loaded from ``config.yaml``."""

    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    roles: RolesConfig = Field(default_factory=RolesConfig)
    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)
    messages: MessagesConfig = Field(default_factory=MessagesConfig)
    cooldowns: CooldownsConfig = Field(default_factory=CooldownsConfig)
    http: HttpConfig = Field(default_factory=HttpConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    moderation: ModerationConfig = Field(default_factory=ModerationConfig)
    onboarding: OnboardingConfig = Field(default_factory=OnboardingConfig)
    automod: AutomodConfig = Field(default_factory=AutomodConfig)
    antiraid: AntiraidConfig = Field(default_factory=AntiraidConfig)
    tickets: TicketsConfig = Field(default_factory=TicketsConfig)
    feeds: FeedsConfig = Field(default_factory=FeedsConfig)
    knowledge: KnowledgeConfig = Field(default_factory=KnowledgeConfig)
    starboard: StarboardConfig = Field(default_factory=StarboardConfig)
    # IANA time zone for dates typed in commands (events, scheduled announcements)
    timezone: str = "Europe/Warsaw"

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown time zone") from None
        return value

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


class ConfigError(Exception):
    """Raised when the YAML config file is missing or invalid."""


def describe_validation_error(exc: ValidationError) -> str:
    """One line for a validation error of Settings or BotConfig."""
    # Only field names and messages; never input values, which may contain secrets.
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}" for err in exc.errors()
    )


def load_bot_config(path: Path) -> BotConfig:
    """Load and validate the YAML config file."""
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"Top level of {path} must be a mapping")
    return BotConfig.model_validate(data)
