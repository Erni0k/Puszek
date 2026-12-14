# Announcements and polls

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

Every option with its limits is in the [command reference](../commands.md#announcements).
