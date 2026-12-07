"""Rules of Discord's built-in AutoMod that Puszek creates and keeps in sync.

Rules are identified by their name prefix and creator, so rules made by staff in the
Discord UI are never touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import discord

from bot.config import (
    MAX_AUTOMOD_EXEMPT_CHANNELS,
    MAX_AUTOMOD_EXEMPT_ROLES,
    NativeAutomodConfig,
)

RULE_PREFIX = "Puszek: "
# Discord's limit for the mention spam rule.
MAX_MENTION_LIMIT = 50
BLOCK_MESSAGE = "This message was blocked by the server's AutoMod."


@dataclass(frozen=True)
class RuleSpec:
    name: str
    trigger: discord.AutoModTrigger


@dataclass
class SyncResult:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def desired_rules(options: NativeAutomodConfig, mention_limit: int) -> list[RuleSpec]:
    """The rules the config asks for. Empty when syncing is turned off."""
    if not options.enabled:
        return []
    T = discord.AutoModRuleTriggerType
    rules: list[RuleSpec] = []
    if options.blocked_words:
        rules.append(
            RuleSpec(
                f"{RULE_PREFIX}blocked words",
                discord.AutoModTrigger(
                    type=T.keyword,
                    keyword_filter=list(options.blocked_words),
                    allow_list=list(options.allowed_words),
                ),
            )
        )
    if options.presets:
        presets = discord.AutoModPresets(**{name: True for name in options.presets})
        rules.append(
            RuleSpec(
                f"{RULE_PREFIX}word lists",
                discord.AutoModTrigger(
                    type=T.keyword_preset, presets=presets, allow_list=list(options.allowed_words)
                ),
            )
        )
    if options.mention_spam:
        rules.append(
            RuleSpec(
                f"{RULE_PREFIX}mention spam",
                discord.AutoModTrigger(
                    type=T.mention_spam,
                    mention_limit=max(1, min(mention_limit, MAX_MENTION_LIMIT)),
                    mention_raid_protection=options.mention_raid_protection,
                ),
            )
        )
    if options.spam:
        rules.append(RuleSpec(f"{RULE_PREFIX}spam", discord.AutoModTrigger(type=T.spam)))
    return rules


def rule_actions(alert_channel_id: int | None) -> list[discord.AutoModRuleAction]:
    actions = [
        discord.AutoModRuleAction(
            type=discord.AutoModRuleActionType.block_message, custom_message=BLOCK_MESSAGE
        )
    ]
    if alert_channel_id is not None:
        actions.append(
            discord.AutoModRuleAction(
                type=discord.AutoModRuleActionType.send_alert_message, channel_id=alert_channel_id
            )
        )
    return actions


def is_own_rule(rule: Any, bot_user_id: int) -> bool:
    return rule.creator_id == bot_user_id and rule.name.startswith(RULE_PREFIX)


async def sync_rules(
    guild: discord.Guild,
    bot_user_id: int,
    specs: list[RuleSpec],
    *,
    exempt_roles: list[int],
    exempt_channels: list[int],
    alert_channel_id: int | None,
) -> SyncResult:
    """Create, update or delete Puszek's AutoMod rules to match ``specs``."""
    result = SyncResult()
    existing = {r.name: r for r in await guild.fetch_automod_rules() if is_own_rule(r, bot_user_id)}
    common: dict[str, Any] = {
        "event_type": discord.AutoModRuleEventType.message_send,
        "actions": rule_actions(alert_channel_id),
        "enabled": True,
        "exempt_roles": [discord.Object(i) for i in exempt_roles[:MAX_AUTOMOD_EXEMPT_ROLES]],
        "exempt_channels": [
            discord.Object(i) for i in exempt_channels[:MAX_AUTOMOD_EXEMPT_CHANNELS]
        ],
        "reason": "Automod: sync with config",
    }
    for spec in specs:
        rule = existing.pop(spec.name, None)
        try:
            if rule is None:
                await guild.create_automod_rule(name=spec.name, trigger=spec.trigger, **common)
                result.created.append(spec.name)
            else:
                await rule.edit(trigger=spec.trigger, **common)
                result.updated.append(spec.name)
        except discord.HTTPException as exc:
            result.failed.append(f"{spec.name} (HTTP {exc.status}: {exc.text[:100]})")
    for name, rule in existing.items():
        try:
            await rule.delete(reason="Automod: rule removed from config")
            result.deleted.append(name)
        except discord.HTTPException as exc:
            result.failed.append(f"{name} (HTTP {exc.status})")
    return result
