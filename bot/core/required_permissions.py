"""Discord permissions the bot asks for when invited, and which feature needs each one.

This list is the source of the invite link (``python -m bot.tools.invite``). The table in
``docs/permissions.md`` must name every permission on it. Administrator is never on it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import discord

# Always needed; cannot be left out of the invite.
CORE = "core"
# Needed only when turned on in config.yaml; left out of the invite unless asked for.
NATIVE_AUTOMOD = "automod.native"
OPTIONAL_FEATURES = frozenset({NATIVE_AUTOMOD})


@dataclass(frozen=True, slots=True)
class PermissionNeed:
    permission: str  # attribute name of discord.Permissions
    features: tuple[str, ...]  # cog names, "core", "bootstrap" or an optional feature


REQUIRED_PERMISSIONS: tuple[PermissionNeed, ...] = (
    PermissionNeed("view_channel", (CORE,)),
    PermissionNeed("send_messages", (CORE,)),
    PermissionNeed("embed_links", (CORE,)),
    PermissionNeed("read_message_history", (CORE,)),
    PermissionNeed("attach_files", ("logging", "tickets")),
    PermissionNeed("view_audit_log", ("logging", "antiraid")),
    PermissionNeed(
        "manage_roles", ("onboarding", "roles", "moderation", "antiraid", "tickets", "bootstrap")
    ),
    PermissionNeed("manage_channels", ("moderation", "antiraid", "tickets", "bootstrap")),
    PermissionNeed("manage_messages", ("moderation", "automod")),
    PermissionNeed("moderate_members", ("moderation", "automod")),
    PermissionNeed("kick_members", ("moderation",)),
    PermissionNeed("ban_members", ("moderation",)),
    # /lock and /lockdown can only deny permissions the bot has itself.
    PermissionNeed("add_reactions", ("moderation",)),
    PermissionNeed("create_public_threads", ("moderation", "suggestions")),
    PermissionNeed("create_private_threads", ("moderation", "tickets")),
    PermissionNeed("send_messages_in_threads", ("moderation", "suggestions", "tickets")),
    # Closing a ticket thread archives and locks it.
    PermissionNeed("manage_threads", ("tickets",)),
    # Enough to start, end and cancel the events the bot created.
    PermissionNeed("create_events", ("events",)),
    PermissionNeed("manage_guild", (NATIVE_AUTOMOD,)),
)


def invite_permissions(
    *, exclude: Iterable[str] = (), optional: Iterable[str] = ()
) -> discord.Permissions:
    """Permissions for the features in use.

    A permission is kept while at least one feature that needs it is in use. Features in
    ``exclude`` are not in use; optional features are in use only when in ``optional``.
    """
    unused = (set(exclude) - {CORE}) | (OPTIONAL_FEATURES - set(optional))
    permissions = discord.Permissions.none()
    for need in REQUIRED_PERMISSIONS:
        if any(feature not in unused for feature in need.features):
            setattr(permissions, need.permission, True)
    return permissions


def all_features() -> set[str]:
    return {feature for need in REQUIRED_PERMISSIONS for feature in need.features}


def invite_url(
    client_id: int, permissions: discord.Permissions, guild_id: int | None = None
) -> str:
    """OAuth2 link that adds the bot with ``permissions`` (to ``guild_id`` if given)."""
    return discord.utils.oauth_url(
        client_id,
        permissions=permissions,
        guild=discord.Object(id=guild_id) if guild_id else discord.utils.MISSING,
        scopes=("bot", "applications.commands"),
        disable_guild_select=guild_id is not None,
    )
