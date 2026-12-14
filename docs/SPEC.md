# Puszek module specification

Puszek replaces **MEE6** and **Carl-bot** on the club server. **Statbot stays** and is out
of scope.

Each module is a separate cog in `bot/cogs/` with its own migration and tests.

## Already in place

| Module | Description |
| --- | --- |
| core | Database, staff levels, cooldowns, error handler, ModLog, embeds, HTTP client |
| system | `/ping`, `/status` (version, uptime, latency) |
| admin | `/config` (view, set, reset) and `/module` (list, enable, disable); admin level only |
| logging | Message, member and server logs with audit log actors; events stored for 90 days. Replaces Carl-bot logging. |
| moderation | Warn, timeout, kick, (temporary) ban, softban with numbered cases, notes and history; warning escalation; purge, slowmode, channel lock and server lockdown. Replaces MEE6 and Carl-bot moderation. |
| automod | Spam (rate, duplicates, emoji, caps), phishing domains, invites, compromised accounts, dangerous attachments and pasted secrets; syncs Discord AutoMod rules, which stay the first layer. Replaces MEE6 and Carl-bot automod. |
| events | Club events as Discord scheduled events with a sign-up button, DM reminders 24 h and 1 h before (restart-safe), weekly repeats, check-in during the event and a CSV attendance export for the board. |
| announcements | `/announce` with a form, ephemeral preview, one optional role ping and scheduling; button polls (optionally anonymous) with results after closing. |
| tickets | `/tickets panel post` with a button per category (question for the board, violation report, appeal, proposal); tickets in private threads or channels visible only to the author and the board, one open ticket per person and category, Claim and Close (with a reason), `.txt` transcripts in the archive channel and the database; anonymous violation reports with the author stored only as a salted hash for rate limiting. |
| antiraid | Join spike lockdown, anti-nuke limits on destructive actions, alerts for new bots, webhooks and Administrator grants, daily structure backups with owner-only restore. |
| feeds | Security news from RSS feeds every 30 minutes, new CISA KEV entries every 6 hours with keyword DMs through `/cve-alerts`, and `/cve` lookups in the NVD with a 24 h cache. |
| knowledge | Tags shown with `/tag` that never ping, managed by moderators with `/tags`, and `/resources` link lists from the config. Replaces Carl-bot tags. |
| suggestions | `/suggest` with a form, For and Against buttons with one changeable vote per person, a discussion thread per suggestion, and `/suggestion status` for moderators with a DM to the author. |
| starboard | Messages with enough star reactions from people other than the author are copied to the starboard channel, and the bot updates the star count on the copy. Private, NSFW and ignored channels are skipped. |

## P1 - required for launch

| Module | Description |
| --- | --- |
| onboarding | Welcome message, rules acceptance with a button that grants the member role, a form that assigns roles (field of study, year, experience) and quarantine of new accounts. No email verification. Replaces MEE6 and Carl-bot welcome messages. |
| roles | Self-role panels with buttons or select menus. Replaces Carl-bot reaction roles. |

## Deferred

- CTF and CTFtime integration
- Internal challenges and ranking
- XP / levels
- Tools (`/encode`, `/hash`)
