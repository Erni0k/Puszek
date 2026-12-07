"""Building log entries from Discord objects.

Everything here is pure (no API calls), so it can be tested with plain mocks. User
content (message text, names, topics) stays a plain string and is escaped by ModLog;
only text the bot builds itself (mentions, timestamps, IDs) is wrapped in ``Trusted``.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import discord

from bot.core.modlog import LogChannel
from bot.utils.embeds import Colour, Field, Trusted, escape_user_text
from bot.utils.secrets import redact_secrets
from bot.utils.time import format_duration

NEW_ACCOUNT_AGE = timedelta(days=7)
NO_TEXT = Trusted("*(no text)*")
NONE_TEXT = Trusted("*(none)*")
LIST_LIMIT = 30


@dataclass(frozen=True, slots=True)
class LogEntry:
    """One log message: an embed for a log channel plus the data stored in the database."""

    kind: str
    channel: LogChannel
    title: str
    description: object | None = None
    fields: tuple[Field, ...] = ()
    colour: discord.Colour = Colour.LOG
    user: discord.abc.User | None = None
    subject_id: int | None = None
    actor_id: int | None = None
    channel_id: int | None = None
    attachment: tuple[str, str] | None = None  # (filename, text)

    def to_text(self) -> str:
        """Plain-text version for storage."""
        lines = [self.title]
        if self.user is not None:
            lines.append(f"User: {self.user} ({self.user.id})")
        if self.description is not None:
            lines.append(str(self.description))
        for name, value, *_ in self.fields:
            lines.append(f"{name}: {value}")
        if self.attachment is not None:
            lines.append(f"--- {self.attachment[0]} ---")
            lines.append(self.attachment[1])
        return "\n".join(lines)


# --- references --------------------------------------------------------------------------


def user_ref(user: discord.abc.User) -> Trusted:
    return Trusted(f"<@{user.id}> ({escape_user_text(str(user))})")


def channel_ref(channel: discord.abc.GuildChannel | discord.Thread | Any) -> Trusted:
    return Trusted(f"<#{channel.id}>")


def named_ref(name: str, object_id: int) -> Trusted:
    """For deleted channels or roles, which can no longer be mentioned."""
    return Trusted(f"{escape_user_text(name)} (`{object_id}`)")


def role_ref(role: discord.Role) -> Trusted:
    if role.is_default():
        return Trusted(escape_user_text("@everyone"))
    return Trusted(f"<@&{role.id}>")


def target_ref(target: discord.Role | discord.abc.User | Any) -> Trusted:
    """A permission overwrite target: a role or a member."""
    if isinstance(target, discord.Role):
        return role_ref(target)
    return Trusted(f"<@{target.id}>")


def timestamp(dt: datetime) -> Trusted:
    return Trusted(f"{discord.utils.format_dt(dt, 'f')} ({discord.utils.format_dt(dt, 'R')})")


def ref_list(refs: Sequence[Trusted]) -> Trusted:
    if not refs:
        return NONE_TEXT
    shown = list(refs[:LIST_LIMIT])
    if len(refs) > LIST_LIMIT:
        shown.append(Trusted(f"… and {len(refs) - LIST_LIMIT} more"))
    return Trusted(", ".join(shown))


# discord.py iterates some permissions under their old API names.
_PERM_DISPLAY_NAMES = {
    "read_messages": "view_channel",
    "external_emojis": "use_external_emojis",
    "external_stickers": "use_external_stickers",
}


def perm_name(name: str) -> str:
    return _PERM_DISPLAY_NAMES.get(name, name).replace("_", " ").title()


def with_actor(entry: LogEntry, actor: discord.abc.User | None) -> LogEntry:
    """Add the user who performed the action (read from the audit log)."""
    if actor is None:
        return entry
    return dataclasses.replace(
        entry, fields=(*entry.fields, ("By", user_ref(actor))), actor_id=actor.id
    )


# --- ignore rules ------------------------------------------------------------------------


def channel_ids(channel: Any) -> set[int]:
    """The channel's ID plus its parent channel (threads) and category IDs."""
    ids = {channel.id}
    for attr in ("parent_id", "category_id"):
        value = getattr(channel, attr, None)
        if isinstance(value, int):
            ids.add(value)
    parent = getattr(channel, "parent", None)
    category_id = getattr(parent, "category_id", None)
    if isinstance(category_id, int):
        ids.add(category_id)
    return ids


def is_ignored_channel(channel: Any, ignored: Iterable[int]) -> bool:
    return not channel_ids(channel).isdisjoint(ignored)


def is_ignored_message(message: Any, *, ignore_bots: bool, ignored: Iterable[int]) -> bool:
    if ignore_bots and message.author.bot:
        return True
    return is_ignored_channel(message.channel, ignored)


# --- message log -------------------------------------------------------------------------


def attachment_lines(attachments: Iterable[Any]) -> list[str]:
    return [f"{a.filename} ({a.size} bytes)" for a in attachments]


def message_edit_entry(before: discord.Message, after: discord.Message) -> LogEntry | None:
    """``None`` when the text did not change (e.g. only an embed was added)."""
    if before.content == after.content:
        return None
    return LogEntry(
        kind="message_edit",
        channel=LogChannel.MESSAGE,
        title="Message edited",
        description=Trusted(f"In {channel_ref(after.channel)} · [Jump]({after.jump_url})"),
        fields=(
            ("Before", redact_secrets(before.content) or NO_TEXT),
            ("After", redact_secrets(after.content) or NO_TEXT),
        ),
        colour=Colour.WARNING,
        user=after.author,
        subject_id=after.author.id,
        channel_id=after.channel.id,
    )


def message_delete_entry(message: discord.Message) -> LogEntry:
    fields: list[Field] = [
        ("Author", user_ref(message.author), True),
        ("Channel", channel_ref(message.channel), True),
        ("Sent", timestamp(message.created_at), True),
    ]
    if message.attachments:
        fields.append(("Attachments", "\n".join(attachment_lines(message.attachments))))
    return LogEntry(
        kind="message_delete",
        channel=LogChannel.MESSAGE,
        title="Message deleted",
        description=redact_secrets(message.content) or NO_TEXT,
        fields=tuple(fields),
        colour=Colour.ERROR,
        user=message.author,
        subject_id=message.author.id,
        channel_id=message.channel.id,
    )


def transcript_line(message: discord.Message) -> str:
    sent = message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    line = f"[{sent}] {message.author} ({message.author.id}): {redact_secrets(message.content)}"
    for attachment in attachment_lines(message.attachments):
        line += f"\n    attachment: {attachment}"
    return line


def bulk_delete_entry(
    channel: Any, messages: Sequence[discord.Message], total: int, now: datetime
) -> LogEntry:
    """``messages`` are the logged (cached, not ignored) messages; ``total`` all deleted."""
    ordered = sorted(messages, key=lambda m: m.created_at)
    text = "\n".join(transcript_line(m) for m in ordered) or "(no cached messages)"
    filename = f"deleted-messages-{channel.id}-{now.strftime('%Y%m%d-%H%M%S')}.txt"
    return LogEntry(
        kind="message_bulk_delete",
        channel=LogChannel.MESSAGE,
        title="Messages bulk deleted",
        description=Trusted(
            f"{total} messages deleted in {channel_ref(channel)}; "
            f"{len(ordered)} in the attached file (the rest were not cached or ignored)."
        ),
        colour=Colour.ERROR,
        channel_id=channel.id,
        attachment=(filename, text + "\n"),
    )


# --- member log --------------------------------------------------------------------------


def member_join_entry(member: discord.Member, now: datetime) -> LogEntry:
    age = now - member.created_at
    new = age < NEW_ACCOUNT_AGE
    fields: list[Field] = [
        ("Member", user_ref(member), True),
        ("Account created", timestamp(member.created_at), True),
        ("Account age", format_duration(age) + (" (new account)" if new else ""), True),
    ]
    if member.guild.member_count is not None:
        fields.append(("Member count", str(member.guild.member_count), True))
    return LogEntry(
        kind="member_join",
        channel=LogChannel.MEMBER,
        title="Member joined",
        fields=tuple(fields),
        colour=Colour.WARNING if new else Colour.SUCCESS,
        user=member,
        subject_id=member.id,
    )


def member_roles(member: discord.Member) -> list[discord.Role]:
    return [role for role in member.roles if not role.is_default()]


def member_leave_entry(member: discord.Member, now: datetime) -> LogEntry:
    fields: list[Field] = [("Member", user_ref(member), True)]
    if member.joined_at is not None:
        fields.append(("Joined", timestamp(member.joined_at), True))
        fields.append(("Time on server", format_duration(now - member.joined_at), True))
    fields.append(("Roles", ref_list([role_ref(r) for r in reversed(member_roles(member))])))
    return LogEntry(
        kind="member_leave",
        channel=LogChannel.MEMBER,
        title="Member left",
        fields=tuple(fields),
        colour=Colour.ERROR,
        user=member,
        subject_id=member.id,
    )


def member_update_entries(
    before: discord.Member, after: discord.Member, now: datetime
) -> list[tuple[LogEntry, discord.AuditLogAction]]:
    """Entries for nickname, role and timeout changes, each with its audit log action."""
    entries: list[tuple[LogEntry, discord.AuditLogAction]] = []
    base = {
        "channel": LogChannel.MEMBER,
        "user": after,
        "subject_id": after.id,
    }

    if before.nick != after.nick:
        entry = LogEntry(
            kind="member_nick",
            title="Nickname changed",
            fields=(
                ("Member", user_ref(after)),
                ("Before", before.nick or NONE_TEXT, True),
                ("After", after.nick or NONE_TEXT, True),
            ),
            colour=Colour.INFO,
            **base,
        )
        entries.append((entry, discord.AuditLogAction.member_update))

    old_roles, new_roles = set(member_roles(before)), set(member_roles(after))
    added = sorted(new_roles - old_roles, key=lambda r: r.position, reverse=True)
    removed = sorted(old_roles - new_roles, key=lambda r: r.position, reverse=True)
    if added or removed:
        fields: list[Field] = [("Member", user_ref(after))]
        if added:
            fields.append(("Added", ref_list([role_ref(r) for r in added])))
        if removed:
            fields.append(("Removed", ref_list([role_ref(r) for r in removed])))
        entry = LogEntry(
            kind="member_roles",
            title="Roles changed",
            fields=tuple(fields),
            colour=Colour.INFO,
            **base,
        )
        entries.append((entry, discord.AuditLogAction.member_role_update))

    old_until, new_until = before.timed_out_until, after.timed_out_until
    if old_until != new_until:
        if new_until is not None and new_until > now:
            entry = LogEntry(
                kind="member_timeout",
                title="Member timed out",
                fields=(
                    ("Member", user_ref(after)),
                    ("Until", timestamp(new_until), True),
                    ("Duration", format_duration(new_until - now), True),
                ),
                colour=Colour.WARNING,
                **base,
            )
        else:
            entry = LogEntry(
                kind="member_timeout_removed",
                title="Timeout removed",
                fields=(("Member", user_ref(after)),),
                colour=Colour.SUCCESS,
                **base,
            )
        entries.append((entry, discord.AuditLogAction.member_update))

    return entries


# --- server log --------------------------------------------------------------------------

_CHANNEL_ATTRS: tuple[tuple[str, str], ...] = (
    ("name", "Name"),
    ("topic", "Topic"),
    ("category", "Category"),
    ("nsfw", "Age-restricted"),
    ("slowmode_delay", "Slowmode (s)"),
    ("bitrate", "Bitrate"),
    ("user_limit", "User limit"),
)

_MISSING = object()


def _show(value: object) -> object:
    if value is None or value == "":
        return NONE_TEXT
    if isinstance(value, discord.CategoryChannel):
        return named_ref(value.name, value.id)
    return str(value)


def channel_type_name(channel: Any) -> str:
    return str(getattr(channel, "type", "channel")).replace("_", " ")


def channel_create_entry(channel: discord.abc.GuildChannel) -> LogEntry:
    fields: list[Field] = [
        ("Channel", channel_ref(channel), True),
        ("Type", channel_type_name(channel), True),
    ]
    if channel.category is not None:
        fields.append(("Category", named_ref(channel.category.name, channel.category.id), True))
    return LogEntry(
        kind="channel_create",
        channel=LogChannel.SERVER,
        title="Channel created",
        fields=tuple(fields),
        colour=Colour.SUCCESS,
        channel_id=channel.id,
    )


def channel_delete_entry(channel: discord.abc.GuildChannel) -> LogEntry:
    return LogEntry(
        kind="channel_delete",
        channel=LogChannel.SERVER,
        title="Channel deleted",
        fields=(
            ("Channel", named_ref(f"#{channel.name}", channel.id), True),
            ("Type", channel_type_name(channel), True),
        ),
        colour=Colour.ERROR,
        channel_id=channel.id,
    )


def _overwrite_state(value: bool | None) -> str:
    return {True: "allow", False: "deny", None: "inherit"}[value]


def overwrite_changes(
    before: Mapping[Any, discord.PermissionOverwrite],
    after: Mapping[Any, discord.PermissionOverwrite],
) -> list[Field]:
    """One field per role or member whose permission overwrite changed."""
    by_id_before = {t.id: (t, o) for t, o in before.items()}
    by_id_after = {t.id: (t, o) for t, o in after.items()}
    fields: list[Field] = []
    for target_id in sorted(by_id_before.keys() | by_id_after.keys()):
        target, old = by_id_before.get(target_id, (None, None))
        target_new, new = by_id_after.get(target_id, (None, None))
        target = target_new or target
        old_values = dict(iter(old)) if old is not None else {}
        new_values = dict(iter(new)) if new is not None else {}
        lines = [
            f"{perm_name(name)}: {_overwrite_state(old_values.get(name))} → "
            f"{_overwrite_state(new_values.get(name))}"
            for name in sorted(old_values.keys() | new_values.keys())
            if old_values.get(name) != new_values.get(name)
        ]
        if old is None:
            label = "Overwrite added"
        elif new is None:
            label = "Overwrite removed"
        elif lines:
            label = "Overwrite changed"
        else:
            continue
        value = Trusted(
            "\n".join([target_ref(target), *(escape_user_text(line) for line in lines)])
        )
        fields.append((label, value))
    return fields


def channel_update_entry(
    before: discord.abc.GuildChannel, after: discord.abc.GuildChannel
) -> tuple[LogEntry, set[discord.AuditLogAction]] | None:
    """``None`` when nothing worth logging changed (e.g. only the position)."""
    fields: list[Field] = [("Channel", channel_ref(after))]
    actions: set[discord.AuditLogAction] = set()
    for attr, label in _CHANNEL_ATTRS:
        old = getattr(before, attr, _MISSING)
        new = getattr(after, attr, _MISSING)
        if old is _MISSING or new is _MISSING or old == new:
            continue
        fields.append((f"{label} before", _show(old), True))
        fields.append((f"{label} after", _show(new), True))
        actions.add(discord.AuditLogAction.channel_update)
    overwrites = overwrite_changes(before.overwrites, after.overwrites)
    if overwrites:
        fields.extend(overwrites)
        actions |= {
            discord.AuditLogAction.overwrite_create,
            discord.AuditLogAction.overwrite_update,
            discord.AuditLogAction.overwrite_delete,
        }
    if not actions:
        return None
    entry = LogEntry(
        kind="channel_update",
        channel=LogChannel.SERVER,
        title="Channel updated" if not overwrites else "Channel permissions updated",
        fields=tuple(fields),
        colour=Colour.WARNING,
        channel_id=after.id,
    )
    return entry, actions


def role_create_entry(role: discord.Role) -> LogEntry:
    granted = [perm_name(name) for name, value in role.permissions if value]
    return LogEntry(
        kind="role_create",
        channel=LogChannel.SERVER,
        title="Role created",
        fields=(
            ("Role", role_ref(role), True),
            ("Name", role.name, True),
            ("Permissions", ", ".join(granted) or NONE_TEXT),
        ),
        colour=Colour.SUCCESS,
    )


def role_delete_entry(role: discord.Role) -> LogEntry:
    return LogEntry(
        kind="role_delete",
        channel=LogChannel.SERVER,
        title="Role deleted",
        fields=(("Role", named_ref(f"@{role.name}", role.id)),),
        colour=Colour.ERROR,
    )


_ROLE_ATTRS: tuple[tuple[str, str], ...] = (
    ("name", "Name"),
    ("colour", "Colour"),
    ("hoist", "Shown separately"),
    ("mentionable", "Mentionable"),
)


def permission_changes(
    before: discord.Permissions, after: discord.Permissions
) -> tuple[list[str], list[str]]:
    """Names of permissions granted and revoked between ``before`` and ``after``."""
    old, new = dict(iter(before)), dict(iter(after))
    granted = [perm_name(n) for n in sorted(new) if new[n] and not old.get(n)]
    revoked = [perm_name(n) for n in sorted(old) if old[n] and not new.get(n)]
    return granted, revoked


def role_update_entry(before: discord.Role, after: discord.Role) -> LogEntry | None:
    fields: list[Field] = [("Role", role_ref(after))]
    for attr, label in _ROLE_ATTRS:
        old, new = getattr(before, attr), getattr(after, attr)
        if old != new:
            fields.append((f"{label} before", str(old), True))
            fields.append((f"{label} after", str(new), True))
    granted, revoked = permission_changes(before.permissions, after.permissions)
    if granted:
        fields.append(("Permissions granted", ", ".join(granted)))
    if revoked:
        fields.append(("Permissions revoked", ", ".join(revoked)))
    if len(fields) == 1:
        return None
    return LogEntry(
        kind="role_update",
        channel=LogChannel.SERVER,
        title="Role permissions updated" if granted or revoked else "Role updated",
        fields=tuple(fields),
        colour=Colour.WARNING,
    )


def webhook_create_entry(channel: Any, name: str | None) -> LogEntry:
    return LogEntry(
        kind="webhook_create",
        channel=LogChannel.SERVER,
        title="Webhook created",
        fields=(
            ("Name", name or NONE_TEXT, True),
            ("Channel", channel_ref(channel), True),
        ),
        colour=Colour.WARNING,
        channel_id=channel.id,
    )


def webhooks_changed_entry(channel: Any) -> LogEntry:
    return LogEntry(
        kind="webhooks_update",
        channel=LogChannel.SERVER,
        title="Webhooks changed",
        fields=(("Channel", channel_ref(channel)),),
        colour=Colour.INFO,
        channel_id=channel.id,
    )


def bot_added_entry(member: discord.Member) -> LogEntry:
    return LogEntry(
        kind="bot_add",
        channel=LogChannel.SERVER,
        title="Bot added",
        fields=(
            ("Bot", user_ref(member), True),
            ("Verified", "yes" if member.public_flags.verified_bot else "no", True),
        ),
        colour=Colour.WARNING,
        user=member,
        subject_id=member.id,
    )


def integration_create_entry(integration: discord.Integration) -> LogEntry:
    fields: list[Field] = [
        ("Name", integration.name, True),
        ("Type", integration.type, True),
    ]
    if integration.user is not None:
        fields.append(("By", user_ref(integration.user), True))
    return LogEntry(
        kind="integration_create",
        channel=LogChannel.SERVER,
        title="Integration added",
        fields=tuple(fields),
        colour=Colour.WARNING,
        actor_id=integration.user.id if integration.user is not None else None,
    )


def integration_delete_entry(integration_id: int, application_id: int | None) -> LogEntry:
    fields: list[Field] = [("Integration ID", Trusted(f"`{integration_id}`"), True)]
    if application_id is not None:
        fields.append(("Application ID", Trusted(f"`{application_id}`"), True))
    return LogEntry(
        kind="integration_delete",
        channel=LogChannel.SERVER,
        title="Integration removed",
        fields=tuple(fields),
        colour=Colour.ERROR,
    )


# --- audit log ---------------------------------------------------------------------------


def match_audit_entry(
    entries: Iterable[discord.AuditLogEntry],
    actions: Iterable[discord.AuditLogAction],
    now: datetime,
    *,
    target_id: int | None = None,
    channel_id: int | None = None,
    window: timedelta = timedelta(seconds=30),
    skip_ids: Iterable[int] = (),
) -> discord.AuditLogEntry | None:
    """The newest entry for one of ``actions`` on ``target_id`` from the last ``window``.

    With ``channel_id`` (webhooks), the entry's new channel must match instead.
    """
    wanted, skipped = set(actions), set(skip_ids)
    for entry in sorted(entries, key=lambda e: e.created_at, reverse=True):
        if entry.action not in wanted or entry.id in skipped:
            continue
        if now - entry.created_at > window:
            continue
        if target_id is not None and getattr(entry.target, "id", None) != target_id:
            continue
        if channel_id is not None:
            channel = getattr(entry.after, "channel", None)
            if getattr(channel, "id", None) != channel_id:
                continue
        return entry
    return None
