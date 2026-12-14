# Events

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

Every option with its limits is in the [command reference](../commands.md#events).
