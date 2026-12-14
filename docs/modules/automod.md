# Automod

Replaces the MEE6 and Carl-bot automod. Discord's built-in AutoMod stays the first layer
(it blocks messages before anyone sees them); Puszek adds the checks Discord cannot do.
Members with a `roles.board` or `roles.moderators` role, the server owner, bots, webhooks
and channels (or categories) in `automod.exempt_channels` are never checked. Every action
is posted to `channels.mod_log`; timeouts go through the moderation module, so they are
numbered, automatic cases (with the moderation module disabled, messages are still
deleted but nobody is timed out).

| Check | Trigger (defaults) | Action |
| --- | --- | --- |
| Message rate | more than `thresholds.spam_message_count` (6) messages in `thresholds.spam_window_seconds` (8 s) | delete the burst, timeout `spam_timeout_minutes` (10) |
| Duplicates | the same text `duplicate_count` (3) times in `duplicate_window_seconds` (30 s), case and spacing ignored | delete the copies, timeout (10 min) |
| Emoji / caps | more than `max_emoji` (15) emoji, or at least `caps_percent` (70%) capitals in a message with `caps_min_letters` (15) letters or more | delete and DM; the `strikes_before_timeout`-th (2nd) such message within 10 minutes also gives a timeout |
| Compromised account | the same message with a link in `compromised_channel_count` (3) channels within `compromised_window_seconds` (10 s) | delete all copies, timeout `compromised_timeout_minutes` (60) |
| Phishing link | a link whose domain (or a parent domain) is on the phishing list or in `blocked_domains` | delete, timeout `phishing_timeout_minutes` (60) |
| Invite | an invite to another server, unless the server is in `allowed_invite_guilds` or the code in `allowed_invite_codes` | delete and DM |
| Attachment | `.exe .scr .bat .ps1 .vbs .js .msi .lnk` (`blocked_extensions`) outside `attachment_channels` | delete and DM |
| Secret | Discord tokens, AWS keys, GitHub tokens, `login:password` / `password: ...` pairs, `user:pass@` in URLs | delete and DM asking to rotate it; the content is never logged |

Edited messages are checked again for secrets, phishing links, invites, emoji and caps.
Forwarded messages and polls are checked too, and so is the text of `/suggest`. A member with
more than 5 deleted messages in 10 minutes gets a timeout (`spam_timeout_minutes`), even if
the rule itself only deletes.

**Links are never opened.** Only the domain of each link is compared with the lists.
The phishing list is downloaded from `automod.phishing_list_url` (by default the public
[discord-phishing-links](https://github.com/nikolaischunk/discord-phishing-links) list)
every `phishing_refresh_hours` (6) through the shared HTTP client, so its host must be in
`http.allowed_domains` (`raw.githubusercontent.com` is there by default). The last list is
stored in the database and keeps working when a download fails. Put false positives in
`automod.allowed_domains`. To decide where an invite leads, the bot asks the Discord API
about the invite code; if Discord cannot be reached, the invite stays.

**Secrets in logs.** The logging module redacts the same secret patterns from logged
message edits and deletions, so a pasted token never ends up in `channels.message_log` or
the database.

**Discord AutoMod sync** (`automod.native`, off by default, needs **Manage Server**): the
bot creates and updates rules named `Puszek: ...` for `blocked_words` / `allowed_words`,
Discord's word `presets`, mention spam (limit `thresholds.max_mentions_per_message`, with
raid protection) and Discord's spam filter. The rules block the message and alert in
`channels.mod_log`; staff roles and `exempt_channels` are exempt. Rules are synced on
startup and with `/automod sync`; rules made by hand in the Discord UI are never touched,
and Puszek rules that are no longer configured are deleted.

| Command | Level | What it does |
| --- | --- | --- |
| `/automod status` | moderator | Show the thresholds in use and the phishing list size |
| `/automod sync` | admin | Sync the Discord AutoMod rules with the config now |
| `/automod refresh` | admin | Download the phishing list now |

**Tuning.**

- Too many false spam timeouts (e.g. people pasting several short lines): raise
  `thresholds.spam_message_count` or lower `thresholds.spam_window_seconds` with
  `/config set` (no restart needed). Raids of fast bots: lower them.
- Repeated "+1" or "gm" messages getting deleted: raise `duplicate_count` or shorten
  `duplicate_window_seconds`.
- Emoji or caps too strict: raise `max_emoji`, `caps_percent` or `caps_min_letters`, or
  `strikes_before_timeout` to only delete. Set `strikes_before_timeout: 1` for an
  immediate timeout.
- Compromised accounts slipping through: lower `compromised_channel_count` to 2 or widen
  `compromised_window_seconds`.
- Channels where these checks get in the way (e.g. a meme channel, a malware analysis
  channel): add them to `exempt_channels` or, for files only, `attachment_channels`.
- Everything except the `thresholds.*` values is read from `config.yaml` at startup.

Every option with its limits is in the [command reference](../commands.md#automod).
