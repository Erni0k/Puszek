# Puszek

Discord bot for a student cybersecurity club. It replaces MEE6 and Carl-bot with a single
self-hosted bot built for one server. See [docs/SPEC.md](docs/SPEC.md) for the planned
modules.

Stack: Python 3.12, discord.py 2.x, SQLAlchemy 2 (async) with SQLite, Alembic,
pydantic-settings. Dependencies are managed with [uv](https://docs.astral.sh/uv/).

## Discord setup

[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) walks through the whole setup: the Developer
Portal, the host, backups and uptime alerts. In short:

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications),
   owned by a team, with **Public Bot** off.
2. Under **Bot, Privileged Gateway Intents** enable **Server Members Intent** and
   **Message Content Intent**. Presence intent is not needed.
3. Invite the bot with the link from `python -m bot.tools.invite APPLICATION_ID --guild-id
   SERVER_ID`. It has the scopes `bot` and `applications.commands` and the permissions
   below. **Do not grant Administrator.**

### Intents

| Intent | Why |
| --- | --- |
| `guilds` | Channels, roles, guild events |
| `members` (privileged) | Joins/leaves, onboarding, moderation, anti-raid |
| `guild_messages` | Message edits and deletions for logging, automod |
| `message_content` (privileged) | Automod and message logging |
| `webhooks` | Logging new webhooks |
| `integrations` | Logging added and removed integrations |
| `moderation` | Audit log entries (anti-nuke, security alerts) and bans |
| `guild_reactions` | Star reactions for the starboard |

### Permissions

The invite script builds the link from this list, kept in
[bot/core/required_permissions.py](bot/core/required_permissions.py). `--exclude MODULE`
leaves out permissions only unused modules need; `--native-automod` adds Manage Server.

| Permission | Needed by |
| --- | --- |
| View Channels, Send Messages, Embed Links, Read Message History | all |
| Manage Roles | onboarding, role panels (the bot's role must be above the roles it assigns) |
| Moderate Members, Kick Members, Ban Members | moderation, automod, anti-raid |
| Manage Messages | moderation (`/purge`), automod |
| Manage Channels, Manage Roles | moderation (`/slowmode`, `/lock`, `/lockdown`) |
| Add Reactions, Create Public Threads, Create Private Threads, Send Messages in Threads | moderation (`/lock` and `/lockdown` can only deny permissions the bot has) |
| View Audit Log | logging, anti-nuke |
| Manage Roles, Manage Channels | anti-nuke (removing roles), `/backup restore` (recreating roles and channels) |
| Manage Server | automod: syncing Discord AutoMod rules (only with `automod.native.enabled`); invite lookups do not need it |
| Create Private Threads, Send Messages in Threads, Read Message History | tickets (mode `thread`) |
| Manage Threads | tickets (mode `thread`: archiving and locking closed tickets) |
| Manage Channels, Read Message History | tickets (mode `channel`: creating and deleting ticket channels) |
| Attach Files | tickets (transcripts in `tickets.archive_channel`) |
| Create Events | events (creating, starting, ending and cancelling the bot's own Discord scheduled events) |
| Attach Files | logging (bulk deletions as a `.txt` file) |
| Create Public Threads, Send Messages in Threads | suggestions, for the discussion thread under each suggestion |
| Manage Channels, Manage Roles | `bot.tools.bootstrap` (creating log channels and roles) |

The bot only works on the server set in `GUILD_ID` and leaves any other server it is added
to. Slash commands are registered only on that server.

## Commands

All commands are slash commands and only work on the home server. Levels: **admin** =
`roles.board` and the server owner, **moderator** = `roles.moderators` (admins too),
**everyone** = any member. Staff replies are ephemeral.

| Command | Level | Module |
| --- | --- | --- |
| `/ping`, `/status` | everyone | system |
| `/config view`, `/config set`, `/config reset` | admin | admin |
| `/module list`, `/module enable`, `/module disable` | admin | admin |
| `/warn`, `/timeout`, `/untimeout`, `/kick`, `/ban`, `/unban`, `/softban` | moderator | moderation |
| `/case view`, `/case edit`, `/history`, `/note` | moderator | moderation |
| `/purge`, `/slowmode`, `/lock`, `/unlock`, `/lockdown`, `/unlockdown` | moderator | moderation |
| `/rules post` | admin | onboarding |
| `/onboarding release` | moderator | onboarding |
| `/roles panel create`, `add`, `remove`, `post`, `list`, `delete` | admin | roles |
| `/automod status` | moderator | automod |
| `/automod sync`, `/automod refresh` | admin | automod |
| `/backup create`, `/backup list` | admin | antiraid |
| `/backup restore` | server owner | antiraid |
| `/event create`, `/event cancel`, `/event list` | moderator | events |
| `/event attendance export` | admin | events |
| `/announce` | admin | announcements |
| `/announcements list`, `/announcements cancel` | admin | announcements |
| `/poll create`, `/poll close` | moderator | announcements |
| `/tickets panel post` | admin | tickets |
| `/cve`, `/cve-alerts subscribe`, `unsubscribe`, `list` | everyone | feeds |
| `/feeds status` | moderator | feeds |
| `/tag`, `/tags list`, `/resources` | everyone | knowledge |
| `/tags add`, `/tags edit`, `/tags delete` | moderator | knowledge |
| `/suggest` | everyone | suggestions |
| `/suggestion status` | moderator | suggestions |

Each module's section below describes its commands and options.

## Configuration

Two files, both ignored by git:

- `.env` holds secrets and deployment settings. Copy from [.env.example](.env.example).

  | Variable | Required | Default |
  | --- | --- | --- |
  | `DISCORD_TOKEN` | yes | |
  | `GUILD_ID` | yes | |
  | `DATABASE_URL` | no | `sqlite+aiosqlite:///data/puszek.db` |
  | `LOG_LEVEL` | no | `INFO` |
  | `CONFIG_PATH` | no | `config.yaml` |
  | `TICKET_HASH_SALT` | no | empty (anonymous ticket reports off) |
  | `NVD_API_KEY` | no | empty (`/cve` limited to 5 NVD requests per 30 s) |
  | `HEARTBEAT_URL` | no | empty (no uptime pings; see [DEPLOYMENT.md](docs/DEPLOYMENT.md#6-uptime-alerts)) |

- `config.yaml` holds channel IDs (including log channels), board and moderator roles,
  thresholds, cooldowns, the time zone and the outgoing HTTP domain allowlist. Copy from
  [config.example.yaml](config.example.yaml). Unknown keys and invalid IDs are rejected at
  startup. Channels (including `channels.alerts`), the member and newcomer roles,
  thresholds, messages, `onboarding.quarantine_days` and `starboard.threshold` can be
  changed at runtime by admins with `/config set`; staff roles, cooldowns and HTTP settings only in this file.

  Outgoing HTTP is limited to `http.allowed_domains`. The default list has
  `raw.githubusercontent.com` for the automod phishing domain list, `www.cisa.gov` for
  the KEV catalog, `services.nvd.nist.gov` for `/cve` and the hosts of the default RSS
  feeds.

### Log channels

The logging module posts to three channels and stores every event in the database for
`logging.retention_days` (90 by default). A task deletes older events every 6 hours.

| Key | What is logged |
| --- | --- |
| `channels.message_log` | Message edits (before and after) and deletions (author, channel, attachments). Bulk deletions come as a `.txt` file. |
| `channels.member_log` | Joins (with account age; accounts under 7 days are flagged), leaves, nickname and role changes, timeouts |
| `channels.server_log` | Channels and roles created, deleted or changed, permission changes, new webhooks, integrations and bots added |

Set the channel IDs in `config.yaml` or at runtime with `/config set channels.message_log
#channel`. `null` (or `/config set ... none`) turns that log off, but the bot still stores
the events. Give the bot **View Audit Log** so server and member log entries show who made the
change, and keep the log channels visible only to staff.

```yaml
logging:
  ignore_bots: true          # skip messages and member events of bots (bot additions are still logged)
  ignored_channels: []       # channel or category IDs; threads inside them are skipped too
  retention_days: 90
```

Messages in tickets are never logged. If moderators can read `message_log`, add channels that
only the board may see to `logging.ignored_channels`, or edits and deletions there end up in
the log.

Only messages in the bot's cache (by default the last 1000 messages it has seen since it
started) can be logged when deleted or edited. These options are read from `config.yaml`
at startup and cannot be changed with `/config`.

### Moderation

All moderation commands need the **moderator** staff level and reply only to the moderator
(ephemeral). Every action gets a numbered case, is posted to `channels.mod_log` and, for
warnings, timeouts, kicks and bans, is sent to the member by DM together with
`moderation.appeal_message` (by default: appeal through a ticket). A reason is required.
The usual role hierarchy applies: nobody can act on themselves, the bot, the server owner
or a member whose highest role is not below their own (and the bot's). This also covers
`/note`, `/unban` and `/case edit`, so nobody can change a case about themselves.

| Command | What it does |
| --- | --- |
| `/warn member reason` | Warn a member; may trigger an escalation step (below) |
| `/timeout member duration reason` | Time out for e.g. `30m`, `2h`, `1d12h` (at most 28 days) |
| `/untimeout member reason` | Remove a timeout |
| `/kick member reason` | Kick a member |
| `/ban user reason [duration] [delete_message_days]` | Ban a member or any user by ID; with `duration` (e.g. `7d`) the ban is lifted automatically |
| `/unban user reason` | Unban a user (also cancels a pending automatic unban) |
| `/softban member reason [delete_message_days]` | Ban and unban right away to delete recent messages (default 1 day) |
| `/case view number` | Show a case |
| `/case edit number reason` | Change a case's reason (logged with the old reason) |
| `/history user` | The user's latest 20 cases, totals and recent warnings |
| `/note user text` | Staff-only note, stored as a case; never sent to the user |
| `/purge amount [user] [bots] [links] [attachments]` | Delete up to 100 recent messages in this channel, optionally only matching ones (pinned and older than 14 days are kept). Refused in log channels and the ticket archive. |
| `/slowmode seconds [channel]` | Set slowmode (0 turns it off, at most 6 hours) |
| `/lock reason [channel]` / `/unlock reason [channel]` | Stop `@everyone` and the member role from writing in a channel, then restore its previous permissions |
| `/lockdown reason` / `/unlockdown reason` | Lock every channel `@everyone` or the member role can see, then restore the exact previous permissions |

**Escalation.** After each warning the bot counts the member's warnings in the last
`moderation.escalation_window_days` days and applies the step with the highest `warns`
value reached. The default config times out for 1 hour at 3 warnings (and at 4) and kicks
at 5 or more. Escalation actions are separate cases marked as automatic.

```yaml
moderation:
  escalation_window_days: 30
  escalation:
    - {warns: 3, action: timeout, duration_minutes: 60}
    - {warns: 5, action: kick}
    # - {warns: 7, action: ban, duration_minutes: 10080}   # omit duration for a permanent ban
  appeal_message: "..."
```

**Temporary bans** are stored in the database and lifted by a task that runs every minute,
so bans that expired while the bot was offline are lifted after a restart. A ban that was
replaced in the meantime (e.g. re-banned by hand) is left in place, and a manual unban
cancels the pending one. While the module is disabled, expired bans wait until it is
enabled again.

**Locks.** `/lock` and `/lockdown` deny Send Messages, Send Messages in Threads, Create
Threads and Add Reactions to `@everyone` and `roles.member`, and store each previous
overwrite (or its absence), so unlocking restores the same permissions. Channels those
roles cannot see (staff channels) are not touched, and categories are skipped. Staff roles
without their own Send Messages overwrite are locked out of public channels too; slash
commands keep working. If some overwrites cannot be restored, run `/unlockdown` again.
Other modules can trigger a lockdown through the service:
`get_moderation(bot).lockdown(guild, reason=...)` from `bot.cogs.moderation`.

The settings above are read from `config.yaml` at startup. The old
`thresholds.warns_before_timeout` key is still accepted but ignored.

### Onboarding

Replaces the MEE6 and Carl-bot welcome messages. There is no email verification.

1. **Roles.** Create a member role (e.g. *Członek*) and a newcomer role (e.g. *Nowy*) below
   the bot's role, without elevated permissions. Give `@everyone` only the rules channel,
   give the member role the normal channels and give the newcomer role a reduced set (for
   example a read-only welcome channel). Set them with `/config set roles.member @Członek`
   and `/config set roles.newcomer @Nowy` (or under `roles` in `config.yaml`).
2. **Channels.** `channels.welcome` gets the welcome message; `channels.rules` is where
   `/rules post` posts by default and what `{rules}` links to.
3. **Welcome message.** `messages.welcome` (also `/config set messages.welcome ...`) with
   the placeholders `{member}` (mention), `{name}` (display name), `{server}` and
   `{rules}`. Only the new member is pinged, whatever the template contains.
4. **Rules.** Set `onboarding.rules_title`, `onboarding.rules_text` and
   `onboarding.accept_label` in `config.yaml`, then run `/rules post [channel]` (admin).
   The button keeps working after restarts; posting again adds a new message.
5. **Form (optional).** `onboarding.survey` holds up to 5 questions (e.g. field of study,
   year, experience level); each is a select menu whose options map to roles. After
   accepting the rules the member gets the form; the chosen option's role is given and the
   other options' roles of that question are removed. Clicking the button again reopens
   the form. Leave the list empty to skip it. See the example in
   [config.example.yaml](config.example.yaml).
6. **Quarantine.** Accounts younger than `onboarding.quarantine_days` (default 7; `0` turns
   it off; also `/config set onboarding.quarantine_days`) get the newcomer role when they
   join and a "New account quarantined" entry in `channels.member_log`. If they accept the
   rules, they get the member role automatically once the account is old enough (a task
   checks every 5 minutes). Moderators can end it early with `/onboarding release member`.

| Command | Level | What it does |
| --- | --- | --- |
| `/rules post [channel]` | admin | Post the rules with the accept button |
| `/onboarding release member` | moderator | End a member's quarantine now |

Roles handed out by onboarding are checked on every use: the bot refuses roles with
elevated permissions, managed roles and roles at or above its own, and never hands out
staff roles through the form.

### Role panels

Self-assignable roles with buttons or a select menu (replaces Carl-bot reaction roles; see
[docs/MIGRATION.md](docs/MIGRATION.md)). All panel commands need the **admin** level.

| Command | What it does |
| --- | --- |
| `/roles panel create name title [description] [style] [exclusive]` | Create a panel; `style` is `buttons` or `select`; `exclusive` allows only one role of the panel at a time |
| `/roles panel add panel role [label] [emoji] [description]` | Add a role (at most 25 per panel) |
| `/roles panel remove panel role` | Remove a role |
| `/roles panel post panel [channel]` | Post the panel; posting again moves it and deletes the old message |
| `/roles panel list` | List panels and where they are posted |
| `/roles panel delete panel` | Delete a panel and its message |

Adding or removing a role updates a posted panel in place. Clicking a button toggles the
role; picking options in a select menu toggles each picked role. Replies are ephemeral and
clicks are limited by `cooldowns.button_*` plus `cooldowns.role_toggle_rate` per
`cooldowns.role_toggle_per_seconds` (3 per 10 s by default).

Only roles below the bot's (and your own) highest role can be added. Roles with
Administrator, Manage Server, Manage Roles, Manage Channels, Ban Members, Kick Members,
Manage Webhooks or other elevated permissions, managed roles, staff roles
(`roles.board`, `roles.moderators`), the member role and the newcomer role are refused.
These checks run again on every click, and the panel, its message and the role in each
button or option are verified against the database, so a modified client cannot get a
role the panel does not offer. Panels keep working after restarts.

### Automod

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

### Anti-raid and anti-nuke

Alerts go to `channels.alerts` (or `channels.mod_log` when it is not set) and ping the
`roles.board` roles (`antiraid.ping_board`). Only these alerts and `/announce` ping roles.
Make the board role mentionable (Server Settings, Roles), since the bot does not get the
Mention Everyone permission.

- **Join spikes.** Joins of `thresholds.raid_join_count` (10) different accounts within
  `thresholds.raid_join_window_seconds` (60 s) start a server lockdown through the
  moderation module (the same as `/lockdown`, so `/unlockdown` ends it) and alert the
  board with the latest joins. The alert is not repeated for 10 minutes. Set
  `antiraid.auto_lockdown: false` to only alert.
- **Anti-nuke.** Channel deletions, role deletions, bans and kicks are counted per person
  from the audit log. More than `antiraid.nuke_action_limit` (5) within
  `antiraid.nuke_window_seconds` (60 s) removes every role the bot can remove from that
  person and alerts the board. The board has to remove managed roles and roles above the
  bot's by hand, and kick the offender if it is a bot. The server owner, Puszek and
  `antiraid.trusted_ids` (users and bots, only editable in `config.yaml`) are never
  limited. Bans and kicks made with Puszek's commands count for the staff member who ran
  them. An automatic kick or ban after `/warn` counts for the person who gave the warning.
- **Security alerts** when someone adds a bot, creates a webhook, creates a role with
  Administrator, adds Administrator to a role or gives a member a role with Administrator.
- **Backups.** Every day at `antiraid.backup_hour_utc` (03:00 UTC) the bot saves channels,
  categories, roles and permission overwrites to `antiraid.backup_dir`
  (`data/backups/backup-YYYYMMDD-HHMMSS.json`) and keeps the newest `backup_keep` (14).
  Members' roles and messages are not part of a backup.

| Command | Level | What it does |
| --- | --- | --- |
| `/backup create` | admin | Save a backup now (at most 2 per hour and person) |
| `/backup list` | admin | List saved backups |
| `/backup restore name` | server owner | Preview the changes, then restore after pressing **Restore** |

A restore never deletes anything. It recreates deleted roles and channels with their
permission overwrites, and sets changed names, permissions, topics and categories back.
Roles and channels created after the backup are left
alone, and channel order is not restored. The bot can only grant permissions it has
itself and edit roles below its own, so Administrator and anything above Puszek's role
are left out and listed in the result.

**Tuning.**

- Big events (e.g. the start of the academic year) cause false lockdowns: raise
  `thresholds.raid_join_count` with `/config set` for the day, or set
  `antiraid.auto_lockdown: false`.
- Staff who clean up many channels or ban many raiders at once: add them to
  `antiraid.trusted_ids`, or raise `nuke_action_limit`. Keep the limit low otherwise: a
  compromised staff account is what anti-nuke is for.
- Anti-nuke needs **View Audit Log**, **Manage Roles** and the bot's role above the staff
  roles it should be able to remove.

### Events

Club events with a Discord scheduled event, a sign-up button, DM reminders and an
attendance list. Dates are typed in `timezone` (`Europe/Warsaw` by default) as
`2026-12-10 18:00` or `10.12.2026 18:00`; Discord shows them to everyone in their own time
zone. Times skipped by the spring clock change (e.g. 02:30 on the last Sunday of March) are
refused.

| Command | Level | What it does |
| --- | --- | --- |
| `/event create title description start end [location] [voice_channel] [announce_in] [weekly]` | moderator | Create the Discord scheduled event and post the announcement with **Sign up** and **I'm here** buttons. Give a `location` (e.g. a room) or a voice or stage channel. `end` can be a time only, such as `20:00`, for the start day. |
| `/event cancel event` | moderator | Cancel the event (and stop its weekly repeats); signed-up members get a DM |
| `/event list` | moderator | Upcoming events with links |
| `/event attendance export event` | admin | The attendance list as a CSV file (ephemeral) |

- **Announcement channel.** `announce_in`, otherwise `channels.events`, otherwise
  `channels.announcements` (both editable with `/config set`).
- **Sign-ups.** Clicking **Sign up** again removes the sign-up. The button works until the
  event ends. Signed-up members get a DM 24 hours and 1 hour before the start. Someone who
  signs up later than that only gets the reminders still ahead. The bot stores reminders per
  member in the database and sends them from a task that runs every minute, so a restart
  does not repeat them. If the bot was offline when the 24 h reminder was due, it sends only
  the 1 h one. It skips members with closed DMs.
- **Attendance.** **I'm here** works only while the event is running. The CSV (UTF-8, opens
  in Excel) lists everyone who signed up or checked in: `user_id, name, signed_up,
  checked_in, checked_in_at` (local time). Names starting with `=`, `+`, `-` or `@` are
  prefixed with `'` so spreadsheets do not run them as formulas.
- **Status.** At the start the bot starts the Discord event and enables **I'm here**; at
  the end it ends the Discord event and disables the buttons.
- **Weekly events** (`weekly: true`). When an occurrence ends, the bot creates the next one
  a week later at the same local time (also across clock changes), with a new Discord event
  and a new announcement. Each occurrence has its own sign-ups and attendance. The bot skips
  weeks it missed while offline. `/event cancel` on the next occurrence ends the series.

### Announcements and polls

| Command | Level | What it does |
| --- | --- | --- |
| `/announce channel [ping] [schedule]` | admin | Opens a form for the title and text (markdown works), then shows an ephemeral preview with **Send** (or **Schedule**) and **Cancel** |
| `/announcements list` | admin | Scheduled announcements not posted yet |
| `/announcements cancel number` | admin | Cancel a scheduled announcement |
| `/poll create question options duration [anonymous] [channel]` | moderator | A poll with one button per option; `options` are 2-10 answers separated by `\|` (e.g. `Mon \| Wed \| Fri`), `duration` e.g. `30m`, `2h`, `1d` (at most 30 days) |
| `/poll close number` | moderator | Close a poll now |

- **Ping.** `ping` notifies one role. The bot allows mentions of that role only, so
  `@everyone`, `@here`, users and other roles in the text never ping. `@everyone` cannot be
  chosen. The role must be mentionable, because the bot has no Mention Everyone permission.
  The preview warns when it is not.
- **Scheduling.** `schedule` takes a date like `/event create` (at least a minute and at
  most a year ahead). Scheduled announcements are stored in the database and posted by a
  task that runs every 30 seconds, also after a restart (late if the bot was offline). If
  the channel or role is gone, the announcement is marked as failed and reported in
  `channels.mod_log`.
- **Polls.** Each member has one vote. Clicking another option changes the vote, and
  clicking the same one removes it. An open poll shows only the number of votes. When it
  closes (at the end, or with `/poll close`), the message shows the counts, percentages and
  winner. Public polls also list who voted for what. Anonymous polls never show voters, and
  the bot deletes their individual votes from the database when they close.

### Tickets

`/tickets panel post [channel]` (admin) posts a panel with one button per category:
**Question for the board**, **Report a violation**, **Appeal a penalty** and **Proposal**,
plus **Report anonymously**. A button opens a form, and the answer starts the ticket.

| Key | Meaning |
| --- | --- |
| `tickets.mode` | `thread` (default): a private thread in `tickets.parent_channel`. `channel`: a text channel in `tickets.category`. |
| `tickets.parent_channel` | Text channel for ticket threads. Members need View Channel there (they can be denied Send Messages) and the board too, or they cannot be added to threads. |
| `tickets.category` | Category for ticket channels. Each channel gets its own permissions: hidden from `@everyone`, open to the author, the `roles.board` roles and the bot. |
| `tickets.archive_channel` | Board-only channel for transcripts. Without it, transcripts are stored in the database only. |
| `tickets.reports_channel` | Board-only channel for anonymous reports. |
| `tickets.open_limit`, `tickets.open_window_hours` | Tickets per person in the window, closed ones included (default 5 per 24 h) |
| `tickets.anonymous_limit`, `tickets.anonymous_window_hours` | Anonymous reports per person in the window (default 3 per 24 h) |
| `tickets.transcript_message_limit` | Messages in a transcript (the oldest ones, default 2000) |
| `tickets.transcript_retention_days` | Days after closing when a transcript is deleted from the database (default 365) |
| `tickets.panel_title`, `tickets.panel_text` | Text above the panel buttons |

These are set in `config.yaml` only, not with `/config set`.

- **Who sees a ticket.** The author and members with a `roles.board` role. In thread mode
  the bot adds the board members to the thread when it opens. It does not add people who
  join the board later. Members with Manage Threads or Administrator see every private
  thread, and Administrator sees every channel, so do not give those to anyone outside the
  board. The
  thread or channel name is the category and number (e.g. `appeal-0007`), never the
  author's name.
- **Limit.** One open ticket per person and category, enforced by the database. If the
  open ticket's thread or channel was deleted (or the ticket was never given one within
  5 minutes), opening a new ticket closes the old one automatically with the reason
  "Ticket place missing" and posts it to `tickets.archive_channel`.
- **Claim and Close.** Every ticket starts with **Claim** (board only; shows who handles
  it) and **Close** (author or board, asks for a reason). Closing stores a `.txt`
  transcript in the database and posts it with the reason to `tickets.archive_channel`.
  It then locks and archives a ticket thread, or deletes a ticket channel. If that fails,
  the bot tells the person closing to do it by hand. Transcripts list time (in `timezone`),
  author name and ID, text, embeds and attachment links. Tokens and passwords are redacted
  like in the logs.
- **Retention.** Every 6 hours the bot deletes transcripts from the database when their
  ticket was closed more than `tickets.transcript_retention_days` days ago. The ticket's
  author, dates and close reason stay. The bot does not delete the files in
  `tickets.archive_channel` or the archived ticket threads, so the board has to delete
  those by hand.
- **Anonymous reports.** The form's text is posted to `tickets.reports_channel` as
  "Anonymous report #N" without the author. The bot stores only an HMAC-SHA256 of the
  author's ID keyed with `TICKET_HASH_SALT` (from `.env`, never in `config.yaml`) to
  enforce `tickets.anonymous_limit`. Nobody can recover the author from it without the
  salt, and the bot never logs the author. Without the salt or the channel, the button tells
  members to open a ticket instead.

Staff levels: members with a `roles.board` role (and the server owner) are **admin**
(`/config`, `/module`); members with a `roles.moderators` role are **moderator**.

### Feeds

The feeds module posts security news and known exploited vulnerabilities and looks up
CVEs. It makes every request through the shared HTTP client, so every host must be in
`http.allowed_domains`.

- **News.** Every `feeds.rss_interval_minutes` (default 30) the bot reads each feed in
  `feeds.rss` and posts new entries to `channels.news`, oldest first. It posts at most
  `feeds.max_entries_per_feed` (default 5) per feed and check, and the rest wait for the
  next check. The bot matches entries by GUID, or by link when there is no GUID, and
  stores them in the database, so a restart does not repost them. On the first check of a
  feed the bot only stores the current entries, so adding a feed does not flood the
  channel.
- **CISA KEV.** Every `feeds.kev_interval_hours` (default 6) the bot reads the
  [KEV catalog](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) and posts
  new entries to `channels.cve_alerts`. It posts at most `feeds.max_kev_per_check`
  (default 10) per check. On the first check it only stores the catalog.
- **`/cve <id>`** shows the score, vector, CWE, KEV status and references of a CVE from
  the [NVD API](https://nvd.nist.gov/developers). The ID must look like `CVE-2021-44228`.
  The bot caches answers for `feeds.cve_cache_hours` (default 24). The NVD allows 5
  requests per 30 s without a key, and the bot keeps to that limit for the whole server.
  `NVD_API_KEY` in `.env` raises the limit to 50. Each member can also look up 3 CVEs per
  30 s.
- **`/cve-alerts subscribe <keyword>`** sends a DM when a new KEV entry matches the
  keyword. The bot matches whole words, ignores case and searches the CVE ID, vendor,
  product, name and description. It sends the DMs even when `channels.cve_alerts` is not
  set. Members need DMs from server members turned on. `/cve-alerts unsubscribe` and
  `/cve-alerts list` manage the keywords, at most `feeds.max_subscriptions_per_user`
  (default 10) per member.
- **`/feeds status`** (moderator) shows the channels, the last check of each source and
  any feed host missing from `http.allowed_domains`.

Set `channels.news` and `channels.cve_alerts` with `/config set`. An empty
`channels.news` turns news off, and `feeds.kev_url: null` turns KEV off.

#### Adding an RSS feed

1. Add the feed to `feeds.rss` in `config.yaml`. The bot shows the name under each post,
   so it must be unique. The URL must use HTTPS:

   ```yaml
   feeds:
     rss:
       - name: Zaufana Trzecia Strona
         url: "https://zaufanatrzeciastrona.pl/feed/"
   ```

2. Add the feed's host, for example `zaufanatrzeciastrona.pl`, to
   `http.allowed_domains`. If the feed redirects, add the host it redirects to as well.
   The HTTP client refuses redirects to plain HTTP, so use the final HTTPS URL.
3. Restart the bot. `/feeds status` shows the new feed after its first check. That check
   only stores the current entries, and the bot posts new entries from the next check on.

The bot reads feeds with feedparser, so RSS and Atom both work. It skips feeds larger than
2 MB.

### Knowledge base

Tags replace Carl-bot tags. `/tag <name>` posts the tag in the channel, and Discord
suggests names while you type. Tag content never pings anyone. The bot shows user and
role mentions and `@everyone` as plain text.

- `/tags add <name>` and `/tags edit <name>` (moderator) open a form for the content. A
  tag holds up to 2000 characters of Discord markdown. Names are lower case and have 1 to
  32 characters: letters a-z, digits, `-` and `_`.
- `/tags delete <name>` (moderator) deletes a tag. The bot logs every change with the
  content to `channels.mod_log`.
- `/tags list` shows all tag names.

`/resources [category]` shows link lists from `knowledge.resources` in `config.yaml`.
Without a category it lists the categories. Links must use HTTPS:

```yaml
knowledge:
  resources:
    - name: Web
      links:
        - title: "PortSwigger Web Security Academy"
          url: "https://portswigger.net/web-security"
          description: "Free web security labs"   # optional
```

### Suggestions

Set `channels.suggestions` to turn the module on.

| Command | Level | What it does |
| --- | --- | --- |
| `/suggest` | everyone | Opens a form for the suggestion and optional details. The bot posts the suggestion in `channels.suggestions` with **For** and **Against** buttons and opens a discussion thread under it. Each member can send 3 suggestions per hour. |
| `/suggestion status number status [comment]` | moderator | Sets the status to approved, rejected or in progress. The bot shows the status and comment on the suggestion and in its thread, sends the author a DM and logs the change in `channels.mod_log`. |

Each member has one vote. Clicking the other button changes the vote, and clicking the
same button again removes it. The message shows the number of votes for and against.
Approved and rejected suggestions take no more votes. Suggestions in progress stay open
for voting.

### Starboard

Set `channels.starboard` to turn the module on. When a message gets
`starboard.threshold` star reactions, the bot copies it to the starboard as an embed with
the author, the text, the first image and a link to the original. The default threshold
is 3. The bot updates the star count above the copy when reactions change. If the count
falls below the threshold or someone deletes the original, the bot deletes the copy.

- The author's own star does not count.
- Messages in private channels, private threads and NSFW channels never reach the
  starboard. A channel is private when `@everyone` cannot see it.
- Messages in the starboard itself and in `starboard.ignored_channels` never reach the
  starboard either. That list takes channel or category IDs.
- The bot skips a thread when it skips the thread's parent channel.
- `starboard.emoji` sets the reaction that counts as a star. The default is ⭐. Write a
  custom emoji as `<:name:id>`.
- Admins can change the threshold with `/config set starboard.threshold`.

## Running locally

```sh
uv sync
cp .env.example .env              # fill in DISCORD_TOKEN and GUILD_ID
cp config.example.yaml config.yaml
uv run alembic upgrade heads
uv run python -m bot.main
```

## Running with Docker

```sh
cp .env.example .env
cp config.example.yaml config.yaml
mkdir -p data
docker compose up -d puszek
docker compose logs -f puszek
```

`docker compose` pulls the image from GHCR (amd64 and arm64); `docker compose build`
builds it from the checkout. The container runs as a non-root user (UID 10001) with a
read-only filesystem, no capabilities and at most 512 MB of memory; only `./data` (the SQLite database) is writable. On Linux, make
`data/` writable for that user: `sudo chown 10001:10001 data`. No ports are exposed.
Migrations run on container start.

The `backup` service makes encrypted off-site backups and needs `backup.env`. Production
setup, the bootstrap script for log channels and roles, updates and token rotation are in
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md); moving over from MEE6 and Carl-bot is in
[docs/MIGRATION.md](docs/MIGRATION.md).

## Development

```sh
uv sync
uv run pre-commit install         # ruff, ruff-format, gitleaks on each commit
uv run ruff check . && uv run ruff format --check .
uv run pytest
uv run bandit -c pyproject.toml -r bot
```

CI (GitHub Actions) runs ruff, pytest, bandit, pip-audit and gitleaks on every push and
pull request. A second workflow builds the bot and backup images for amd64 and arm64 and
publishes them to GHCR from `main` and from `v*` tags.

See [CLAUDE.md](CLAUDE.md) for project rules and how to add a new module (cog).

## Security

See [SECURITY.md](SECURITY.md) for how to report vulnerabilities.
[docs/SECURITY-REVIEW.md](docs/SECURITY-REVIEW.md) lists the findings of the last security
review, the accepted risks and a pentest checklist for club members.
