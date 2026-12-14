"""Parsing of RSS/Atom feeds, the CISA KEV catalog and NVD CVE records.

Everything here is pure: input is bytes or decoded JSON, output is plain dataclasses.
All feed data is untrusted; text is cleaned here and escaped when it is displayed.
"""

from __future__ import annotations

import calendar
import html
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import feedparser

from bot.core.errors import InvalidInputError

# Keys are stored in a String(512) column.
MAX_KEY_LENGTH = 512
SUMMARY_LENGTH = 300

# "<" ends a match too, so a long run of "<" is scanned once, not once per character.
_TAG_RE = re.compile(r"<[^<>]*>")
_SPACE_RE = re.compile(r"\s+")
_CVE_RE = re.compile(r"CVE-(\d{4})-(\d{4,7})", re.IGNORECASE)


def clean_text(raw: object, limit: int | None = None) -> str:
    """Plain text from feed HTML: tags removed, entities decoded, whitespace collapsed."""
    text = html.unescape(_TAG_RE.sub(" ", str(raw or "")))
    text = _SPACE_RE.sub(" ", text).strip()
    if limit is not None and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def web_url(raw: object) -> str | None:
    """``raw`` if it is a plain http(s) URL that is safe to use as an embed link."""
    url = str(raw or "").strip()
    if re.fullmatch(r"https?://[^\s<>\"']{1,2000}", url):
        return url
    return None


# --- RSS / Atom --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FeedEntry:
    key: str
    title: str
    url: str | None
    summary: str
    published: datetime | None


def _entry_time(entry: Any) -> datetime | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime.fromtimestamp(calendar.timegm(parsed), UTC)


def entry_key(entry: Any) -> str | None:
    """The deduplication key: the GUID (``id``) if present, otherwise the link."""
    key = str(entry.get("id") or entry.get("link") or "").strip()
    return key[:MAX_KEY_LENGTH] or None


def parse_feed(raw: bytes) -> list[FeedEntry]:
    """Entries of an RSS or Atom document, in feed order. Entries without a GUID and
    link are skipped. Raises :class:`ValueError` if nothing can be parsed."""
    parsed = feedparser.parse(raw)
    if parsed.bozo and not parsed.entries:
        raise ValueError("not a valid feed")
    entries = []
    for entry in parsed.entries:
        key = entry_key(entry)
        if key is None:
            continue
        entries.append(
            FeedEntry(
                key=key,
                title=clean_text(entry.get("title"), 256) or "(no title)",
                url=web_url(entry.get("link")),
                summary=clean_text(entry.get("summary"), SUMMARY_LENGTH),
                published=_entry_time(entry),
            )
        )
    return entries


class Keyed(Protocol):
    @property
    def key(self) -> str: ...


def select_new[T: Keyed](items: Iterable[T], seen: set[str], limit: int) -> list[T]:
    """Items whose key is not in ``seen``, oldest first, at most ``limit``.

    Feeds and the KEV catalog list the newest entry first, so the order is reversed.
    Duplicates within ``items`` are returned once.
    """
    picked: list[T] = []
    keys: set[str] = set()
    for item in reversed(list(items)):
        if item.key in seen or item.key in keys:
            continue
        keys.add(item.key)
        picked.append(item)
        if len(picked) >= limit:
            break
    return picked


# --- CISA KEV ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class KevEntry:
    cve_id: str
    vendor: str
    product: str
    name: str
    description: str
    required_action: str
    date_added: str
    due_date: str
    ransomware: str
    cwes: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return self.cve_id

    def search_text(self) -> str:
        return " ".join((self.cve_id, self.vendor, self.product, self.name, self.description))


def parse_kev(data: Any) -> list[KevEntry]:
    """Entries of the KEV catalog, newest first. Entries with an
    invalid CVE ID are skipped. Raises :class:`ValueError` if the shape is wrong."""
    if not isinstance(data, dict) or not isinstance(data.get("vulnerabilities"), list):
        raise ValueError("not a KEV catalog")
    entries = []
    for item in data["vulnerabilities"]:
        if not isinstance(item, dict):
            continue
        try:
            cve_id = normalize_cve_id(str(item.get("cveID", "")))
        except ValueError:
            continue
        cwes = item.get("cwes")
        entries.append(
            KevEntry(
                cve_id=cve_id,
                vendor=clean_text(item.get("vendorProject"), 100),
                product=clean_text(item.get("product"), 100),
                name=clean_text(item.get("vulnerabilityName"), 256),
                description=clean_text(item.get("shortDescription"), 1000),
                required_action=clean_text(item.get("requiredAction"), 500),
                date_added=clean_text(item.get("dateAdded"), 20),
                due_date=clean_text(item.get("dueDate"), 20),
                ransomware=clean_text(item.get("knownRansomwareCampaignUse"), 20),
                cwes=tuple(clean_text(c, 20) for c in cwes[:5]) if isinstance(cwes, list) else (),
            )
        )
    # Newest first, like the catalog today; the stable sort keeps catalog order per day.
    entries.sort(key=lambda entry: entry.date_added, reverse=True)
    return entries


# --- keywords ----------------------------------------------------------------------------

KEYWORD_MIN = 2
KEYWORD_MAX = 50


def normalize_keyword(raw: str) -> str:
    """Lower-case keyword with single spaces. Raises :class:`InvalidInputError`."""
    keyword = _SPACE_RE.sub(" ", raw).strip().casefold()
    if not KEYWORD_MIN <= len(keyword) <= KEYWORD_MAX:
        raise InvalidInputError(f"A keyword needs {KEYWORD_MIN} to {KEYWORD_MAX} characters.")
    if not re.search(r"\w", keyword):
        raise InvalidInputError("A keyword needs at least one letter or digit.")
    return keyword


def keyword_matches(keyword: str, text: str) -> bool:
    """Whole-word, case-insensitive match: ``ios`` matches "Apple iOS" but not "bios"."""
    pattern = rf"(?<!\w){re.escape(keyword)}(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def match_subscriptions(
    entries: Iterable[KevEntry], subscriptions: Iterable[tuple[int, str]]
) -> dict[int, list[KevEntry]]:
    """For each subscribed member, the entries that match any of their keywords."""
    keywords: dict[int, list[str]] = {}
    for user_id, keyword in subscriptions:
        keywords.setdefault(user_id, []).append(keyword)
    matches: dict[int, list[KevEntry]] = {}
    for entry in entries:
        text = entry.search_text()
        for user_id, words in keywords.items():
            if any(keyword_matches(word, text) for word in words):
                matches.setdefault(user_id, []).append(entry)
    return matches


# --- NVD ---------------------------------------------------------------------------------


def normalize_cve_id(raw: str) -> str:
    """``CVE-YYYY-NNNN`` (four or more digits) in upper case. Raises
    :class:`InvalidInputError`."""
    match = _CVE_RE.fullmatch(raw.strip())
    if not match or not 1999 <= int(match.group(1)) <= 2100:
        raise InvalidInputError("Use the format CVE-YYYY-NNNN, e.g. CVE-2021-44228.")
    return f"CVE-{match.group(1)}-{match.group(2)}"


@dataclass(frozen=True, slots=True)
class CveDetails:
    cve_id: str
    description: str
    published: str
    status: str
    score: float | None = None
    severity: str | None = None
    vector: str | None = None
    cvss_version: str | None = None
    cwes: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    kev_added: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CveDetails:
        return cls(**data)


# Newest CVSS version first; within a version the NVD's own ("Primary") score wins.
_CVSS_KEYS = ("cvssMetricV40", "cvssMetricV31", "cvssMetricV30", "cvssMetricV2")


def _cvss(metrics: Any) -> tuple[float | None, str | None, str | None, str | None]:
    if not isinstance(metrics, dict):
        return None, None, None, None
    for key in _CVSS_KEYS:
        items = [m for m in metrics.get(key) or [] if isinstance(m, dict)]
        items.sort(key=lambda m: m.get("type") != "Primary")
        for item in items:
            data = item.get("cvssData") or {}
            score = data.get("baseScore")
            if isinstance(score, int | float):
                severity = data.get("baseSeverity") or item.get("baseSeverity")
                return (
                    float(score),
                    clean_text(severity, 20) or None,
                    clean_text(data.get("vectorString"), 200) or None,
                    clean_text(data.get("version"), 10) or None,
                )
    return None, None, None, None


def parse_nvd(data: Any) -> CveDetails | None:
    """The first CVE in an NVD API 2.0 response, or ``None`` if there is none.
    Raises :class:`ValueError` if the shape is wrong."""
    if not isinstance(data, dict) or not isinstance(data.get("vulnerabilities"), list):
        raise ValueError("not an NVD response")
    if not data["vulnerabilities"]:
        return None
    cve = data["vulnerabilities"][0].get("cve")
    if not isinstance(cve, dict):
        raise ValueError("not an NVD response")
    cve_id = normalize_cve_id(str(cve.get("id", "")))
    descriptions = [d for d in cve.get("descriptions") or [] if isinstance(d, dict)]
    english = next((d for d in descriptions if d.get("lang") == "en"), None)
    description = english or (descriptions[0] if descriptions else {})
    cwes: list[str] = []
    for weakness in cve.get("weaknesses") or []:
        for item in weakness.get("description") or []:
            value = clean_text(item.get("value"), 30)
            if value.startswith("CWE-") and value not in cwes:
                cwes.append(value)
    references = [
        url
        for ref in cve.get("references") or []
        if isinstance(ref, dict) and (url := web_url(ref.get("url")))
    ]
    score, severity, vector, version = _cvss(cve.get("metrics"))
    return CveDetails(
        cve_id=cve_id,
        description=clean_text(description.get("value"), 2000),
        # ISO timestamps; only the date is shown
        published=clean_text(cve.get("published"))[:10],
        status=clean_text(cve.get("vulnStatus"), 40),
        score=score,
        severity=severity,
        vector=vector,
        cvss_version=version,
        cwes=cwes[:5],
        references=references[:5],
        kev_added=clean_text(cve.get("cisaExploitAdd"))[:10] or None,
    )
