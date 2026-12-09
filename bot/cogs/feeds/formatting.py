"""Embeds for feed entries, KEV entries and CVE lookups. Feed text is escaped."""

from __future__ import annotations

import discord

from bot.cogs.feeds.parsing import CveDetails, FeedEntry, KevEntry
from bot.utils.embeds import Colour, Trusted, bullet_list, make_embed

NVD_DETAIL_URL = "https://nvd.nist.gov/vuln/detail/{cve_id}"

_SEVERITY_COLOURS = {
    "CRITICAL": discord.Colour.dark_red(),
    "HIGH": discord.Colour.red(),
    "MEDIUM": discord.Colour.orange(),
    "LOW": discord.Colour.gold(),
}


def news_embed(source: str, entry: FeedEntry) -> discord.Embed:
    embed = make_embed(
        entry.title, entry.summary or None, colour=Colour.INFO, footer=source, timestamp=False
    )
    embed.url = entry.url
    embed.timestamp = entry.published
    return embed


def kev_embed(entry: KevEntry) -> discord.Embed:
    fields = [
        ("Vendor / product", f"{entry.vendor} {entry.product}".strip() or "-", True),
        ("Added", entry.date_added or "-", True),
        ("Due date", entry.due_date or "-", True),
        ("Ransomware use", entry.ransomware or "-", True),
    ]
    if entry.cwes:
        fields.append(("CWE", ", ".join(entry.cwes), True))
    if entry.required_action:
        fields.append(("Required action", entry.required_action, False))
    embed = make_embed(
        f"{entry.cve_id}: {entry.name}",
        entry.description or None,
        colour=Colour.ERROR,
        fields=fields,
        footer="CISA Known Exploited Vulnerabilities",
    )
    embed.url = NVD_DETAIL_URL.format(cve_id=entry.cve_id)
    return embed


def cve_embed(details: CveDetails) -> discord.Embed:
    if details.score is not None:
        score = f"{details.score:.1f} {details.severity or ''}".strip()
        if details.cvss_version:
            score += f" (CVSS {details.cvss_version})"
    else:
        score = "Not scored yet"
    fields: list[tuple[object, object, bool]] = [
        ("Score", score, True),
        ("Published", details.published or "-", True),
        ("Status", details.status or "-", True),
    ]
    if details.vector:
        fields.append(("Vector", Trusted(f"`{details.vector.replace('`', '')}`"), False))
    if details.cwes:
        fields.append(("CWE", ", ".join(details.cwes), True))
    if details.kev_added:
        fields.append(("CISA KEV", f"Known exploited, added {details.kev_added}", True))
    if details.references:
        fields.append(("References", bullet_list(details.references), False))
    colour = _SEVERITY_COLOURS.get((details.severity or "").upper(), Colour.INFO)
    embed = make_embed(
        details.cve_id,
        details.description or "No description.",
        colour=colour,
        fields=fields,
        footer="Source: NVD",
    )
    embed.url = NVD_DETAIL_URL.format(cve_id=details.cve_id)
    return embed
