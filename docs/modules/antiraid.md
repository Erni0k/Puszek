# Anti-raid and anti-nuke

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
  Members' roles and messages are not part of a backup. Channels the bot cannot see are
  left out: Discord gives the bot only a placeholder for them. The daily backup posts
  how many it skipped and their IDs to the alert channel, without a ping.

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
are left out and listed in the result. Channels the bot could not see at backup time, or
cannot see now, are listed under **Cannot be restored** and not touched.

**Board channels.** For them to be backed up, the bot has to see them:

1. In each board channel or its category, *Edit Channel, Permissions*: add the **Puszek**
   role and allow **View Channel** only.
2. Add the channel or category IDs to `logging.ignored_channels` in `config.yaml` and
   restart the bot, so their messages do not go to `message_log`.

Older backup files may list hidden channels under the name `___hidden___`. A restore
skips those too.

**Tuning.**

- Big events (e.g. the start of the academic year) cause false lockdowns: raise
  `thresholds.raid_join_count` with `/config set` for the day, or set
  `antiraid.auto_lockdown: false`.
- Staff who clean up many channels or ban many raiders at once: add them to
  `antiraid.trusted_ids`, or raise `nuke_action_limit`. Keep the limit low otherwise: a
  compromised staff account is what anti-nuke is for.
- Anti-nuke needs **View Audit Log**, **Manage Roles** and the bot's role above the staff
  roles it should be able to remove.

Every option with its limits is in the [command reference](../commands.md#antiraid).
