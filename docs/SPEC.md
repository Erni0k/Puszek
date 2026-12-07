# Puszek module specification

Puszek replaces **MEE6** and **Carl-bot** on the club server. **Statbot stays** and is out
of scope.

Each module is a separate cog in `bot/cogs/` with its own migration and tests.

## Already in place

| Module | Description |
| --- | --- |
| system | `/ping`, `/status` (version, uptime, latency) |

## P1 - required for launch

| Module | Description |
| --- | --- |
| onboarding | Rules acceptance with a button that grants the member role. No email verification. |
| moderation | Warn, timeout, kick, ban with a case system (numbered cases, reasons, history per user). |
| logging | Logs and audit: message edits/deletes, joins/leaves, role and moderation changes to log channels. |
| self-roles | Self-assignable roles via buttons or select menus. |
| admin | Bot administration: `/config` (view and change settings) and `/module` (enable or disable modules). Board only. |

## P2

| Module | Description |
| --- | --- |
| automod | Spam, mention flood, invite and link filters with configurable thresholds. |
| antiraid | Anti-raid (join spikes) and anti-nuke (mass channel or role deletion, mass bans). |
| events | Club events: create, announce, RSVP, reminders. |
| announcements | Announcements and polls. |
| tickets | Support tickets in private threads. |
| news | Security news and CVE feeds (RSS) posted to a channel. |
| knowledge | Knowledge base with tags (`/tag`). |

## P3

| Module | Description |
| --- | --- |
| suggestions | Suggestion box with voting. |
| starboard | Highlights messages that reach a reaction threshold. |

## Deferred

- CTF and CTFtime integration
- Internal challenges and ranking
- XP / levels
- Tools (`/encode`, `/hash`)
