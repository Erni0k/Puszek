"""Server structure backups (channels, roles, permission overwrites) and restore plans.

Snapshots are plain pydantic models saved as JSON. Restoring never deletes anything:
missing roles and channels are recreated and changed ones are set back; roles and
channels created after the backup are left alone. Channels Discord hides from the bot
are saved by ID only and never restored.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import discord
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bot.utils.channels import HIDDEN_CHANNEL_NAME, is_obfuscated

# 2: channels hidden from the bot are left out and listed in ``hidden_channels``.
BACKUP_VERSION = 2
BACKUP_NAME_RE = re.compile(r"^backup-\d{8}-\d{6}\.json$")
MAX_BACKUP_BYTES = 10_000_000

SUPPORTED_KINDS = frozenset({"text", "news", "voice", "stage_voice", "category", "forum"})


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class OverwriteData(_Model):
    id: int
    type: Literal["role", "member"]
    allow: int = Field(ge=0)
    deny: int = Field(ge=0)


class RoleData(_Model):
    id: int
    name: str = Field(max_length=100)
    permissions: int = Field(ge=0)
    colour: int = Field(default=0, ge=0)
    hoist: bool = False
    mentionable: bool = False
    position: int = 0
    managed: bool = False
    default: bool = False


class ChannelData(_Model):
    id: int
    name: str = Field(max_length=100)
    type: str
    position: int = 0
    category_id: int | None = None
    topic: str | None = Field(default=None, max_length=4096)
    nsfw: bool = False
    slowmode_delay: int = Field(default=0, ge=0)
    bitrate: int | None = None
    user_limit: int | None = None
    overwrites: list[OverwriteData] = Field(default_factory=list)


class Backup(_Model):
    version: int = BACKUP_VERSION
    guild_id: int
    guild_name: str = ""
    created_at: datetime
    roles: list[RoleData] = Field(default_factory=list)
    channels: list[ChannelData] = Field(default_factory=list)
    hidden_channels: list[int] = Field(default_factory=list)

    def hidden_channel_ids(self) -> set[int]:
        """Channels hidden from the bot. Version 1 files saved them as real channels
        under the placeholder name."""
        if self.version >= 2:
            return set(self.hidden_channels)
        return {c.id for c in self.channels if c.name == HIDDEN_CHANNEL_NAME}

    def role(self, role_id: int) -> RoleData | None:
        return next((r for r in self.roles if r.id == role_id), None)

    def channel(self, channel_id: int) -> ChannelData | None:
        return next((c for c in self.channels if c.id == channel_id), None)


class BackupError(Exception):
    """A backup file is missing, too large or invalid. The message is user-facing."""


# --- snapshot ----------------------------------------------------------------------------


def overwrite_data(target: Any, overwrite: discord.PermissionOverwrite) -> OverwriteData:
    allow, deny = overwrite.pair()
    kind: Literal["role", "member"] = "role" if isinstance(target, discord.Role) else "member"
    if isinstance(target, discord.Object) and target.type is discord.Role:
        kind = "role"
    return OverwriteData(id=target.id, type=kind, allow=allow.value, deny=deny.value)


def snapshot_guild(guild: discord.Guild, now: datetime) -> Backup:
    roles = [
        RoleData(
            id=role.id,
            name=role.name,
            permissions=role.permissions.value,
            colour=role.colour.value,
            hoist=role.hoist,
            mentionable=role.mentionable,
            position=role.position,
            managed=role.managed,
            default=role.is_default(),
        )
        for role in guild.roles
    ]
    channels = [
        ChannelData(
            id=channel.id,
            name=channel.name,
            type=str(channel.type),
            position=channel.position,
            category_id=channel.category_id,
            topic=getattr(channel, "topic", None),
            nsfw=bool(getattr(channel, "nsfw", False)),
            slowmode_delay=int(getattr(channel, "slowmode_delay", 0) or 0),
            bitrate=getattr(channel, "bitrate", None),
            user_limit=getattr(channel, "user_limit", None),
            overwrites=[overwrite_data(t, o) for t, o in channel.overwrites.items()],
        )
        for channel in guild.channels
        if not is_obfuscated(channel)
    ]
    return Backup(
        guild_id=guild.id,
        guild_name=guild.name,
        created_at=now,
        roles=roles,
        channels=channels,
        hidden_channels=[c.id for c in guild.channels if is_obfuscated(c)],
    )


# --- files -------------------------------------------------------------------------------


def backup_name(now: datetime) -> str:
    return f"backup-{now:%Y%m%d-%H%M%S}.json"


def save_backup(backup: Backup, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / backup_name(backup.created_at)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(backup.model_dump_json(indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def list_backups(directory: Path) -> list[str]:
    """Backup file names, newest first."""
    if not directory.is_dir():
        return []
    names = [p.name for p in directory.iterdir() if p.is_file() and BACKUP_NAME_RE.match(p.name)]
    return sorted(names, reverse=True)


def prune_backups(directory: Path, keep: int) -> list[str]:
    """Delete all but the newest ``keep`` backups. Returns the deleted names."""
    removed = list_backups(directory)[keep:]
    for name in removed:
        (directory / name).unlink(missing_ok=True)
    return removed


def load_backup(directory: Path, name: str) -> Backup:
    """Load a backup by file name. Names are checked against a strict pattern, so no
    path outside ``directory`` can be read."""
    if not BACKUP_NAME_RE.match(name):
        raise BackupError("Unknown backup name.")
    path = directory / name
    if not path.is_file():
        raise BackupError("That backup does not exist.")
    if path.stat().st_size > MAX_BACKUP_BYTES:
        raise BackupError("That backup file is too large.")
    try:
        return Backup.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, ValidationError) as exc:
        raise BackupError("That backup file is invalid.") from exc


# --- restore plan ------------------------------------------------------------------------

ROLE_FIELDS = ("name", "permissions", "colour", "hoist", "mentionable")
CHANNEL_FIELDS = ("name", "topic", "nsfw", "slowmode_delay", "category_id")


def _overwrite_map(channel: ChannelData) -> dict[int, OverwriteData]:
    return {o.id: o for o in channel.overwrites}


@dataclass
class RestorePlan:
    recreate_roles: list[RoleData] = field(default_factory=list)
    update_roles: list[tuple[RoleData, list[str]]] = field(default_factory=list)
    recreate_channels: list[ChannelData] = field(default_factory=list)
    update_channels: list[tuple[ChannelData, list[str]]] = field(default_factory=list)
    # Roles and channels created after the backup: left alone.
    extra_roles: list[int] = field(default_factory=list)
    extra_channels: list[int] = field(default_factory=list)
    # Entries that cannot be restored (managed roles, unsupported channel types,
    # channels hidden from the bot).
    skipped: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (
            self.recreate_roles
            or self.update_roles
            or self.recreate_channels
            or self.update_channels
        )

    def lines(self) -> list[str]:
        out = [f"Recreate role **{r.name}**" for r in self.recreate_roles]
        out += [f"Restore role **{r.name}** ({', '.join(f)})" for r, f in self.update_roles]
        out += [f"Recreate {c.type} channel **{c.name}**" for c in self.recreate_channels]
        out += [f"Restore channel **{c.name}** ({', '.join(f)})" for c, f in self.update_channels]
        return out


def plan_restore(backup: Backup, current: Backup) -> RestorePlan:
    """What restoring ``backup`` onto the server as it is now (``current``) would do."""
    plan = RestorePlan()
    for role in backup.roles:
        now = current.role(role.id)
        if now is None:
            if role.managed or role.default:
                plan.skipped.append(f"role {role.name} (managed by an integration)")
            else:
                plan.recreate_roles.append(role)
            continue
        if role.managed:
            continue
        fields = [f for f in ROLE_FIELDS if getattr(role, f) != getattr(now, f)]
        if role.default:
            fields = [f for f in fields if f == "permissions"]
        if fields:
            plan.update_roles.append((role, fields))

    # A channel hidden from the bot now is missing from ``current`` but not deleted, and
    # one hidden in the backup has no real data: touching either would break it.
    backup_hidden = backup.hidden_channel_ids()
    hidden = backup_hidden | current.hidden_channel_ids()
    backup_channels = backup_hidden | {c.id for c in backup.channels}
    plan.skipped += [
        f"channel {channel_id} (hidden from the bot)"
        for channel_id in sorted(hidden & backup_channels)
    ]

    # Categories first, so channels can be put back into recreated categories.
    ordered = sorted(backup.channels, key=lambda c: (c.type != "category", c.position))
    for channel in ordered:
        if channel.id in hidden:
            continue
        now = current.channel(channel.id)
        if now is None:
            if channel.type in SUPPORTED_KINDS:
                plan.recreate_channels.append(channel)
            else:
                plan.skipped.append(f"{channel.type} channel {channel.name}")
            continue
        fields = [f for f in CHANNEL_FIELDS if getattr(channel, f) != getattr(now, f)]
        if _overwrite_map(channel) != _overwrite_map(now):
            fields.append("permissions")
        if fields:
            plan.update_channels.append((channel, fields))

    backup_roles = {r.id for r in backup.roles}
    plan.extra_roles = [r.id for r in current.roles if r.id not in backup_roles]
    plan.extra_channels = [c.id for c in current.channels if c.id not in backup_channels]
    return plan


# --- applying ----------------------------------------------------------------------------


@dataclass
class RestoreReport:
    done: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    # Permissions the bot does not have itself were dropped (Discord refuses them).
    reduced: list[str] = field(default_factory=list)


def mask_permissions(value: int, allowed: int) -> int:
    return value & allowed


def build_overwrites(
    channel: ChannelData, role_map: dict[int, int], allowed: int
) -> dict[discord.Object, discord.PermissionOverwrite]:
    """Overwrites for ``channel`` with recreated role IDs swapped in and permissions
    limited to what the bot itself has."""
    result: dict[discord.Object, discord.PermissionOverwrite] = {}
    for ow in channel.overwrites:
        target_type = discord.Role if ow.type == "role" else discord.Member
        target = discord.Object(id=role_map.get(ow.id, ow.id), type=target_type)
        result[target] = discord.PermissionOverwrite.from_pair(
            discord.Permissions(mask_permissions(ow.allow, allowed)),
            discord.Permissions(mask_permissions(ow.deny, allowed)),
        )
    return result


def _reduced(channel: ChannelData, allowed: int) -> bool:
    return any((ow.allow | ow.deny) & ~allowed for ow in channel.overwrites)


async def apply_restore(guild: discord.Guild, plan: RestorePlan, reason: str) -> RestoreReport:
    """Carry out ``plan`` best effort; every step that fails is reported, none raises."""
    report = RestoreReport()
    me = guild.me
    allowed = me.guild_permissions.value
    role_map: dict[int, int] = {}

    for data in plan.recreate_roles:
        perms = mask_permissions(data.permissions, allowed)
        if perms != data.permissions:
            report.reduced.append(f"role {data.name}")
        try:
            role = await guild.create_role(
                name=data.name,
                permissions=discord.Permissions(perms),
                colour=discord.Colour(data.colour),
                hoist=data.hoist,
                mentionable=data.mentionable,
                reason=reason,
            )
        except discord.HTTPException as exc:
            report.failed.append(f"recreate role {data.name} (HTTP {exc.status})")
            continue
        role_map[data.id] = role.id
        report.done.append(f"recreated role {data.name}")

    for data, fields in plan.update_roles:
        role = guild.get_role(data.id)
        if role is None or (not role.is_default() and role >= me.top_role):
            report.failed.append(f"restore role {data.name} (above the bot's role)")
            continue
        perms = mask_permissions(data.permissions, allowed)
        if perms != data.permissions:
            report.reduced.append(f"role {data.name}")
        kwargs: dict[str, Any] = {"permissions": discord.Permissions(perms)}
        if not role.is_default():
            kwargs |= {
                "name": data.name,
                "colour": discord.Colour(data.colour),
                "hoist": data.hoist,
                "mentionable": data.mentionable,
            }
        try:
            await role.edit(reason=reason, **kwargs)
        except discord.HTTPException as exc:
            report.failed.append(f"restore role {data.name} (HTTP {exc.status})")
            continue
        report.done.append(f"restored role {data.name} ({', '.join(fields)})")

    channel_map: dict[int, int] = {}

    def category_for(data: ChannelData) -> discord.CategoryChannel | None:
        if data.category_id is None:
            return None
        found = guild.get_channel(channel_map.get(data.category_id, data.category_id))
        return found if isinstance(found, discord.CategoryChannel) else None

    for data in plan.recreate_channels:
        overwrites = build_overwrites(data, role_map, allowed)
        if _reduced(data, allowed):
            report.reduced.append(f"channel {data.name}")
        common: dict[str, Any] = {"overwrites": overwrites, "reason": reason}
        try:
            if data.type == "category":
                created: Any = await guild.create_category(data.name, **common)
            elif data.type in ("text", "news"):
                created = await guild.create_text_channel(
                    data.name,
                    category=category_for(data),
                    topic=data.topic or "",
                    nsfw=data.nsfw,
                    slowmode_delay=data.slowmode_delay,
                    news=data.type == "news",
                    **common,
                )
            elif data.type == "voice":
                created = await guild.create_voice_channel(
                    data.name,
                    category=category_for(data),
                    user_limit=data.user_limit or 0,
                    **common,
                )
            elif data.type == "stage_voice":
                created = await guild.create_stage_channel(
                    data.name, category=category_for(data), **common
                )
            else:
                created = await guild.create_forum(
                    data.name, category=category_for(data), topic=data.topic or "", **common
                )
        except discord.HTTPException as exc:
            report.failed.append(f"recreate channel {data.name} (HTTP {exc.status})")
            continue
        channel_map[data.id] = created.id
        report.done.append(f"recreated {data.type} channel {data.name}")

    for data, fields in plan.update_channels:
        channel = guild.get_channel(data.id)
        if channel is None:
            report.failed.append(f"restore channel {data.name} (gone)")
            continue
        kwargs = {"name": data.name}
        if "permissions" in fields:
            kwargs["overwrites"] = build_overwrites(data, role_map, allowed)
            if _reduced(data, allowed):
                report.reduced.append(f"channel {data.name}")
        if "category_id" in fields and not isinstance(channel, discord.CategoryChannel):
            kwargs["category"] = category_for(data)
        if isinstance(channel, discord.TextChannel | discord.ForumChannel):
            kwargs["topic"] = data.topic or ""
            kwargs["nsfw"] = data.nsfw
            kwargs["slowmode_delay"] = data.slowmode_delay
        try:
            await channel.edit(reason=reason, **kwargs)
        except discord.HTTPException as exc:
            report.failed.append(f"restore channel {data.name} (HTTP {exc.status})")
            continue
        report.done.append(f"restored channel {data.name} ({', '.join(fields)})")
    return report
