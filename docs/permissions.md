# Permissions

The invite link asks for the permissions below. The bot never needs Administrator. The script
builds the link from [bot/core/required_permissions.py](../bot/core/required_permissions.py).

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

The link has Manage Server only with `--native-automod`.

To leave out permissions of modules you will not use:

```sh
uv run python -m bot.tools.invite APPLICATION_ID --guild-id SERVER_ID --exclude events tickets
```

## Role order

The bot can only give, remove or moderate roles below its own. Put the **Puszek** role above the
member, newcomer and panel roles, and below the board's roles. Anti-nuke can only remove staff
roles that are below Puszek.

## Intents

Turn on the two privileged intents, **Server Members Intent** and **Message Content Intent**, in
the Developer Portal. The bot does not use the Presence Intent.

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
