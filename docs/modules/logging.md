# Logging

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
