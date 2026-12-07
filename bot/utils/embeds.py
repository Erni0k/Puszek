"""Embed helpers with one consistent style.

Every text passed to these helpers is treated as untrusted and escaped (markdown and
mentions) unless it is wrapped in :class:`Trusted`. Wrap only text the bot built itself,
such as ``Trusted(member.mention)`` or a code block around escaped content.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import discord

ZWSP = "​"

TITLE_LIMIT = 256
DESCRIPTION_LIMIT = 4096
FIELD_NAME_LIMIT = 256
FIELD_VALUE_LIMIT = 1024
FOOTER_LIMIT = 2048
MAX_FIELDS = 25


class Colour:
    INFO = discord.Colour.blurple()
    SUCCESS = discord.Colour.green()
    WARNING = discord.Colour.gold()
    ERROR = discord.Colour.red()
    LOG = discord.Colour.dark_grey()


class Trusted(str):
    """Text built by the bot; inserted without escaping."""

    __slots__ = ()


def escape_mentions(text: str) -> str:
    """Neutralise user, role, channel and command mentions plus ``@everyone``/``@here``."""
    return text.replace("@", f"@{ZWSP}").replace("<", f"<{ZWSP}")


def escape_user_text(text: str) -> str:
    """Escape markdown and mentions in untrusted text."""
    return escape_mentions(discord.utils.escape_markdown(str(text)))


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def safe(value: object, limit: int) -> str:
    """Escape ``value`` unless it is :class:`Trusted`, then fit it into ``limit``."""
    text = value if isinstance(value, Trusted) else escape_user_text(str(value))
    return truncate(text, limit) or ZWSP


Field = tuple[object, object] | tuple[object, object, bool]


def make_embed(
    title: object | None = None,
    description: object | None = None,
    *,
    colour: discord.Colour = Colour.INFO,
    fields: Iterable[Field] = (),
    footer: object | None = None,
    timestamp: bool = True,
) -> discord.Embed:
    """Build an embed in the house style. All text is escaped unless :class:`Trusted`."""
    embed = discord.Embed(
        title=safe(title, TITLE_LIMIT) if title is not None else None,
        description=safe(description, DESCRIPTION_LIMIT) if description is not None else None,
        colour=colour,
        timestamp=discord.utils.utcnow() if timestamp else None,
    )
    for field in list(fields)[:MAX_FIELDS]:
        add_field(embed, *field)
    if footer is not None:
        embed.set_footer(text=safe(footer, FOOTER_LIMIT))
    return embed


def add_field(embed: discord.Embed, name: object, value: object, inline: bool = False) -> None:
    embed.add_field(
        name=safe(name, FIELD_NAME_LIMIT),
        value=safe(value, FIELD_VALUE_LIMIT),
        inline=inline,
    )


def info_embed(title: object, description: object | None = None, **kwargs) -> discord.Embed:
    return make_embed(title, description, colour=Colour.INFO, **kwargs)


def success_embed(title: object, description: object | None = None, **kwargs) -> discord.Embed:
    return make_embed(title, description, colour=Colour.SUCCESS, **kwargs)


def warning_embed(title: object, description: object | None = None, **kwargs) -> discord.Embed:
    return make_embed(title, description, colour=Colour.WARNING, **kwargs)


def error_embed(title: object, description: object | None = None, **kwargs) -> discord.Embed:
    return make_embed(title, description, colour=Colour.ERROR, **kwargs)


def bullet_list(items: Sequence[object]) -> Trusted:
    """A markdown list whose items are escaped individually."""
    return Trusted("\n".join(f"- {safe(item, FIELD_VALUE_LIMIT)}" for item in items))
