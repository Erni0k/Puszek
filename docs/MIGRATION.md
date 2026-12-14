# Migrating from MEE6 and Carl-bot

Puszek takes over from MEE6 and Carl-bot one feature at a time, so the server always has
moderation and logs. To undo a step, turn the old bot's feature back on. Statbot stays (see [Statbot](#statbot)).

Deployment itself (Discord application, host, backups, alerts) is in
[DEPLOYMENT.md](DEPLOYMENT.md).

## Order

| Stage | Where | Puszek | MEE6 and Carl-bot |
| --- | --- | --- | --- |
| 0. Inventory | club server | not there yet | unchanged; write down their setup |
| 1. Test | test server | all modules | not needed |
| 2. Logs only | club server | only `logging` on | unchanged |
| 3. Switch over | club server | turn on one feature at a time | turn off the same feature |
| 4. Removal | club server | everything on | kicked |

Plan at least a week for stage 2 and a few days per feature in stage 3. Note the date of
each step in the board's channel, so everyone knows which bot does what.

### Stage 0: inventory

Before changing anything, write down (or screenshot) what the old bots do today, in the
MEE6 and Carl-bot dashboards and with their list commands:

- welcome messages: channel, text, role given on join;
- reaction role messages: channel, emojis and roles, mode (see Appendix A);
- log channels and which events go where;
- automod rules: banned words, link and invite filters, spam limits, punishments,
  exempt roles and channels;
- tags: names and contents (Carl-bot `?tag list`, then `?tag raw <name>` for each);
- moderation: the mute role, if any, the warning punishments, who has moderator rights
  in each bot;
- anything else they do (levels, custom commands, timers), to decide whether it is still
  needed. Levels and XP are deferred in Puszek ([SPEC.md](SPEC.md)).

Old warnings and cases cannot be imported. Export or screenshot the infraction history of
members with recent warnings, and keep it with the board.

### Stage 1: test server

1. Create a test server and a second application *Puszek (test)* ([DEPLOYMENT.md, section
   2](DEPLOYMENT.md#21-team-first-then-the-application)). The club bot cannot join the
   test server, because it leaves every server except `GUILD_ID`.
2. Run it with the test token and `GUILD_ID` of the test server, on a laptop (`uv run`)
   or in a separate directory on the host with its own `.env`, `config.yaml` and `data/`.
3. Create the channels and roles with the bootstrap script, then copy the club setup from
   the inventory into `config.yaml`.
4. Go through the *Test* column of every checklist below with two accounts: a moderator
   and an ordinary member.
5. Test a backup and a restore ([DEPLOYMENT.md, section 7](DEPLOYMENT.md#7-backups)).

### Stage 2: club server, logs only

1. Invite Puszek with the generated link ([DEPLOYMENT.md, section
   3](DEPLOYMENT.md#3-inviting-the-bot)) and start it.
2. **Right away**, before members notice anything, turn off every module except logging
   (`admin` and `system` cannot be turned off):

   ```
   /module disable name:moderation
   /module disable name:automod
   /module disable name:antiraid
   /module disable name:onboarding
   /module disable name:roles
   /module disable name:events
   /module disable name:announcements
   /module disable name:tickets
   /module disable name:feeds
   /module disable name:knowledge
   /module disable name:suggestions
   /module disable name:starboard
   ```

   `/module list` shows the result. The state is stored in the database, so it survives
   restarts and updates.
3. Run the bootstrap script for the log channels, put the IDs in `config.yaml` and
   restart.
4. For a week, compare Puszek's logs with Carl-bot's. Every deletion, edit, join, leave
   and role change should show up in both, with the right moderator from the audit log.

A disabled module runs no commands, listeners or tasks, so the bot only reads and logs.

### Stage 3: switch over feature by feature

Switch the features in this order. For each one, turn it on in Puszek, turn it off in the
old bot and check it, all on the same day. If something is wrong, turn it off in Puszek and back on
in the old bot, fix the problem and try again. Never leave both on, or members get two
welcome messages, two punishments or two deleted-message entries.

1. Logs
2. Moderation
3. Automod (and anti-raid)
4. Tags
5. Welcome and onboarding
6. Reaction roles
7. The new modules (events, announcements, tickets, feeds, suggestions, starboard). They
   replace nothing, so turn them on when the board is ready.

### Stage 4: removing MEE6 and Carl-bot

When every checklist is done and a week has passed without going back:

1. Kick MEE6 and Carl-bot (*Server Settings, Integrations*, or right click on the bot
   and choose *Kick*). Their slash commands disappear with them.
2. Delete their managed roles if Discord left them, and channel permission overwrites that
   name them.
3. Delete leftovers: Carl-bot reaction role messages, the old mute role (after removing
   its channel overwrites), log channels nobody reads any more.
4. In the MEE6 and Carl-bot dashboards, remove the server or ask for its data to be
   deleted, if the dashboard offers it.
5. Check *Server Settings, Integrations* and the audit log for webhooks or apps the old
   bots left behind.

## Checklists

Each checklist says what to set up in Puszek, what to turn off in the old bot and what to
test. The [module pages](modules/index.md) describe every option.

### Welcome messages

| | |
| --- | --- |
| Puszek | `onboarding` module: `channels.welcome`, `messages.welcome`, rules with `/rules post`, member and newcomer roles, optional form. Details in Appendix B. |
| Turn off | MEE6 *Welcome* plugin; Carl-bot *Welcome* (join message, autorole). |
| Test | Join with a second account: one welcome message only, quarantine for a new account, the rules button gives the member role, the form assigns roles. |

- [ ] Welcome channel and text copied (placeholders converted, Appendix B)
- [ ] Member and newcomer roles set and below the Puszek role
- [ ] Rules posted with `/rules post`; the old rules message with a reaction removed
- [ ] Old join message and autorole off in both bots
- [ ] Tested with a second account

### Reaction roles

| | |
| --- | --- |
| Puszek | `roles` module: one panel per Carl-bot message, see Appendix A. |
| Turn off | Carl-bot *Reaction Roles* (delete the messages or turn the feature off). |
| Test | Every button or option toggles the right role for a non-staff account; exclusive panels remove the other role. |

- [ ] Every Carl-bot message has a panel (`/roles panel list`)
- [ ] Panels posted, old messages deleted
- [ ] Tested with a non-staff account

### Logs

| | |
| --- | --- |
| Puszek | `logging` module: `channels.message_log`, `member_log`, `server_log` (bootstrap creates them), `mod_log` for moderation. View Audit Log permission. |
| Turn off | Carl-bot *Logging* (all log channels); MEE6 *Moderator* logs, if used. |
| Test | Edit and delete a message, bulk delete with `/purge`, join and leave, change a nickname and a role, create and delete a channel: each shows up once, with the moderator who did it. |

- [ ] Log channels visible to staff only
- [ ] `logging.ignored_channels` covers channels nobody should log (for example a board-only channel, if the board wants that)
- [ ] One week of side-by-side logs compared in stage 2
- [ ] Carl-bot logging off; its log channels archived or deleted

### Automod

| | |
| --- | --- |
| Puszek | `automod` module: spam, duplicates, emoji, caps, phishing, invites, compromised accounts, attachments, secrets. Banned words go into Discord AutoMod through `automod.native` (needs `--native-automod` in the invite) or are set up by hand in *Server Settings, AutoMod*. `antiraid` for join spikes and anti-nuke. |
| Turn off | MEE6 *Moderator* auto-moderation; Carl-bot *Automod*. Keep Discord AutoMod rules: Puszek leaves rules it did not make alone. |
| Test | With a non-staff account: spam a few messages, post an invite to another server, a phishing test domain from `automod.blocked_domains`, a `.exe` file and a fake token. Each is deleted once, with one entry in `mod_log`. |

- [ ] Banned words from the inventory moved to `automod.native.blocked_words` or to Discord AutoMod
- [ ] Exempt channels and roles moved (`automod.exempt_channels`; staff roles are always exempt)
- [ ] Punishments compared: MEE6 and Carl-bot actions with Puszek timeouts and `moderation.escalation`
- [ ] Old automod off in both bots, the same day
- [ ] `antiraid` on; `channels.alerts` set and the board role mentionable

### Tags

| | |
| --- | --- |
| Puszek | `knowledge` module: `/tags add <name>` for each Carl-bot tag. Names: lower case, a-z, digits, `-`, `_`, up to 32 characters. |
| Turn off | Carl-bot tags (*Tags* in the dashboard, or delete them with `?tag delete`). |
| Test | `/tag <name>` shows every tag; mentions in tags do not ping. |

- [ ] Every tag recreated (Carl-bot TagScript like `{user}` or `{args}` becomes plain text)
- [ ] Members told that `?tag name` is now `/tag name`
- [ ] Carl-bot tags removed

### Moderation

| | |
| --- | --- |
| Puszek | `moderation` module: `roles.moderators` and `roles.board` in `config.yaml`, `channels.mod_log`, `moderation.escalation`, `moderation.appeal_message`. |
| Turn off | MEE6 *Moderator* plugin commands; Carl-bot moderation commands (disable them in the dashboard or restrict them to nobody). |
| Test | As a moderator on a test account: `/warn`, `/timeout`, `/untimeout`, `/kick`, `/ban` with a duration, `/unban`, `/case view`, `/history`, `/purge`, `/lock` and `/unlock`. A moderator cannot act on the board or on someone with a higher role. |

- [ ] Moderator and board roles in `config.yaml`
- [ ] Mute role replaced by Discord timeouts. Members muted with the old role get a timeout or are unmuted, then the role and its channel overwrites are deleted
- [ ] Old infraction history exported (stage 0)
- [ ] Moderators know the new commands (`/warn` instead of `!warn` or `?warn`, `/timeout` instead of mute)
- [ ] Old moderation commands off

## Statbot

Statbot stays. It collects message and voice activity statistics, so it needs to see
the channels it counts, and nothing else.

What it needs:

| Permission | Why |
| --- | --- |
| View Channels | see the channels it counts |
| Read Message History | count messages |
| Send Messages, Embed Links | answer its commands, in the channels where they are used |
| Manage Channels | only for stat counter channels (for example a member count in a channel name), on those channels only |

What to do:

1. *Server Settings, Roles, Statbot*: remove everything except **View Channels**,
   **Read Message History**, **Send Messages**, **Embed Links** and **Use Application
   Commands**. In particular remove **Administrator**, **Manage Server**, **Manage
   Roles**, **Manage Channels**, **Manage Webhooks**, **Mention @everyone** and every
   moderation permission. If its invite asked for Administrator, this role edit fixes it.
   You do not need to invite it again.
2. If you use stat counter channels, give Statbot **Manage Channels** only on those
   channels (channel settings, *Permissions*, add Statbot), not on the role.
3. Hide channels whose activity should not be counted, or whose content it should not
   see: board, staff, log and ticket channels. Add Statbot to the channel or category
   permissions with **View Channel: denied**. Puszek's `puszek-logs` category and private
   ticket threads are already hidden from it, because Statbot's role is not allowed in
   them.
4. Keep Statbot's role below Puszek and the staff roles, so it can never manage them.
5. In *Server Settings, Integrations, Statbot*, limit who can use its commands if they
   should be staff-only.
6. In the Statbot dashboard, only board members should have access.

When Statbot asks for new permissions after an update, decide whether they are needed
before granting them.

## Appendix A: Carl-bot reaction roles to role panels

Carl-bot hands out roles when members react to a message. Puszek uses role panels with
buttons or a select menu instead. Members get an ephemeral confirmation of every change, and
panels keep working after restarts. Each Carl-bot reaction role message
becomes one panel.

### 1. Write down what Carl-bot has

For every reaction role message (Carl-bot dashboard, section *Reaction Roles*), note:

- the channel and the message text,
- each emoji and the role it gives,
- the mode of the message, if it is not the normal one (for example *unique*).

### 2. Check the roles

Puszek refuses some roles that Carl-bot may have allowed:

- roles at or above the bot's highest role: move Puszek's role above them in
  *Server Settings, Roles*;
- roles with Administrator, Manage Server, Manage Roles, Manage Channels, Ban Members,
  Kick Members, Manage Webhooks or other elevated permissions: such a role should never be
  self-assignable, so remove the permission or keep the role off the panel;
- staff roles (`roles.board`, `roles.moderators`), the member role and the newcomer role:
  these are handed out by staff or by onboarding only.

### 3. Recreate each message as a panel

| Carl-bot | Puszek |
| --- | --- |
| Reaction role message | `/roles panel create`, then `/roles panel add` for each role |
| Message text or embed | `title` and `description` of the panel (without a description the panel lists its roles) |
| Emoji and role | `/roles panel add panel role emoji:<emoji> label:<text>` |
| Normal mode (react to add, unreact to remove) | default: clicking toggles the role |
| *Unique* mode (one role at a time) | `exclusive:True` |
| Many roles on one message | `style:select` keeps it compact (up to 25 roles) |
| Other modes (verify, reversed, binding, temporary, limits) | not supported; use onboarding for the rules role |

Example: a Carl-bot message in `#roles` with 🔴 for *CTF*, 🔵 for *Web* and 🟢 for *Forensics*:

```
/roles panel create name:interests title:Pick your interests style:buttons
/roles panel add panel:interests role:@CTF emoji:🔴
/roles panel add panel:interests role:@Web emoji:🔵
/roles panel add panel:interests role:@Forensics emoji:🟢
/roles panel post panel:interests channel:#roles
```

A *unique* message with year roles:

```
/roles panel create name:year title:Year of study style:select exclusive:True
/roles panel add panel:year role:@1st year
/roles panel add panel:year role:@2nd year
/roles panel post panel:year channel:#roles
```

Custom emojis must come from a server the bot is in, or posting fails. Labels
default to the role name.

### 4. Switch over

1. Post all panels and test them with a non-staff account (`/roles panel list` shows
   where each one is).
2. Delete the Carl-bot reaction role messages, or turn off reaction roles in the Carl-bot
   dashboard, so members do not use both.
3. Members keep the roles they already have, so you do not reassign anything.

## Appendix B: MEE6 and Carl-bot welcome messages to onboarding

1. Turn off the welcome message in the MEE6 and Carl-bot dashboards.
2. Copy the text into `messages.welcome` (`/config set messages.welcome ...`). Replace the
   placeholders: MEE6 `{user}` and Carl-bot `{user.mention}` become `{member}`,
   `{user.name}`-style names become `{name}`, the server name becomes `{server}`.
3. Set `channels.welcome`, then the onboarding roles and rules as described in the
   [Onboarding](modules/onboarding.md). If Carl-bot gave a role on joining or on a reaction under the
   rules, that is now the member role given by the button under `/rules post`.
