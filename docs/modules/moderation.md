# Moderation

All moderation commands need the **moderator** staff level and reply only to the moderator
(ephemeral). Every action gets a numbered case, is posted to `channels.mod_log` and, for
warnings, timeouts, kicks and bans, is sent to the member by DM together with
`moderation.appeal_message` (by default: appeal to a board member). A reason is required.
The usual role hierarchy applies: nobody can act on themselves, the bot, the server owner
or a member whose highest role is not below their own (and the bot's). This also covers
`/note`, `/unban` and `/case edit`, so nobody can change a case about themselves.

The reply to an action shows the case with two buttons: **Edit reason** (the same as
`/case edit`) and **History** (the same as `/history`). `/case view` has them too. The
buttons check the staff level on every click and work for about 14 minutes.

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
| `/history user` | The user's cases (10 per page), totals and recent warnings |
| `/note user text` | Staff-only note, stored as a case; never sent to the user |
| `/purge amount [user] [bots] [links] [attachments]` | Delete up to 100 recent messages in this channel, optionally only matching ones (pinned and older than 14 days are kept). Refused in log channels. |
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

Every option with its limits is in the [command reference](../commands.md#moderation).
