"""The panel's change log: the ``panel_audit`` table and ``channels.mod_log``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import discord

from bot.cogs.panel.models import PanelAudit
from bot.core.errors import report_error
from bot.core.logging import redact
from bot.core.modlog import LogChannel
from bot.utils.embeds import Trusted, truncate
from bot.utils.secrets import redact_secrets

if TYPE_CHECKING:
    from bot.core.bot import PuszekBot

FIELD_LIMIT = 1000


def to_json(bot: PuszekBot, value: Any) -> str | None:
    """``value`` as JSON with the bot's own secrets and secret-looking text removed."""
    if value is None:
        return None
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return redact_secrets(redact(text, bot.secrets))


async def _store(
    bot: PuszekBot,
    actor_id: int,
    action: str,
    target: str | None,
    before: str | None,
    after: str | None,
) -> None:
    async with bot.db() as session, session.begin():
        session.add(
            PanelAudit(actor_id=actor_id, action=action, target=target, before=before, after=after)
        )


async def record_auth_event(bot: PuszekBot, actor_id: int, action: str) -> None:
    """A login or logout. Stored in the table only."""
    await _store(bot, actor_id, action, None, None, None)


async def record_change(
    bot: PuszekBot,
    actor: discord.Member,
    action: str,
    target: str | None = None,
    *,
    before: Any = None,
    after: Any = None,
) -> None:
    """Store a change made in the panel and post it to ``channels.mod_log``.

    Called after the change is saved, so it never raises: if the table cannot take the
    entry, the error is reported and the post in ``mod_log`` says so. The client still gets
    the answer for the change that went through.

    ``before`` and ``after`` must be JSON-serialisable; never pass secrets.
    """
    before_json, after_json = to_json(bot, before), to_json(bot, after)
    error_id = None
    try:
        await _store(bot, actor.id, action, target, before_json, after_json)
    except Exception as error:
        error_id = await report_error(bot, error, f"panel audit {action}")
    fields: list[tuple[str, object, bool]] = [("Action", action, True)]
    if target is not None:
        fields.append(("Target", target, True))
    for name, value in (("Before", before_json), ("After", after_json)):
        if value is not None:
            code = truncate(value, FIELD_LIMIT - 8).replace("```", "'''")
            fields.append((name, Trusted(f"```\n{code}\n```"), False))
    if error_id is not None:
        fields.append(("Audit", f"Not stored in panel_audit (error {error_id})", False))
    await bot.modlog.send(LogChannel.MOD, title="Panel change", fields=fields, user=actor)
