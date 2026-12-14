# Tickets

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

Every option with its limits is in the [command reference](../commands.md#tickets).
