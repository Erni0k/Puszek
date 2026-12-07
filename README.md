# Puszek

Discord bot for a student cybersecurity club. It replaces MEE6 and Carl-bot with a single
self-hosted bot built for one server. See [docs/SPEC.md](docs/SPEC.md) for the planned
modules.

Stack: Python 3.12, discord.py 2.x, SQLAlchemy 2 (async) with SQLite, Alembic,
pydantic-settings. Dependencies are managed with [uv](https://docs.astral.sh/uv/).

## Discord setup

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications)
   and add a bot.
2. Under **Bot -> Privileged Gateway Intents** enable **Server Members Intent** and
   **Message Content Intent**. Presence intent is not needed.
3. Invite the bot with the scopes `bot` and `applications.commands` and the permissions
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

### Permissions

The base bot (`/ping`, `/status`) only needs the first group. Modules add the rest as they
are implemented.

| Permission | Needed by |
| --- | --- |
| View Channels, Send Messages, Embed Links, Read Message History | all |
| Manage Roles | onboarding, self-roles (the bot's role must be above the roles it assigns) |
| Moderate Members, Kick Members, Ban Members | moderation, automod, anti-raid |
| Manage Messages | moderation (`/purge`), automod, starboard |
| Manage Channels, Manage Roles | moderation (`/slowmode`, `/lock`, `/lockdown`), onboarding, self-roles |
| Add Reactions, Create Public Threads, Create Private Threads, Send Messages in Threads | moderation (`/lock` and `/lockdown` can only deny permissions the bot has) |
| View Audit Log | logging, anti-nuke |
| Create Private Threads, Manage Threads, Send Messages in Threads | tickets |
| Attach Files | logging (bulk deletions as a `.txt` file), events, polls |
| Add Reactions, Use External Emojis | events, polls, starboard |

The bot only works on the server set in `GUILD_ID` and leaves any other server it is added
to. Slash commands are registered only on that server.

## Configuration

Two files, both ignored by git:

- `.env` - secrets and deployment settings. Copy from [.env.example](.env.example).

  | Variable | Required | Default |
  | --- | --- | --- |
  | `DISCORD_TOKEN` | yes | |
  | `GUILD_ID` | yes | |
  | `DATABASE_URL` | no | `sqlite+aiosqlite:///data/puszek.db` |
  | `LOG_LEVEL` | no | `INFO` |
  | `CONFIG_PATH` | no | `config.yaml` |

- `config.yaml` - channel IDs (including log channels), board and moderator roles,
  thresholds, cooldowns and the outgoing HTTP domain allowlist. Copy from
  [config.example.yaml](config.example.yaml). Unknown keys and invalid IDs are rejected at
  startup. Channels, the member role, thresholds and messages can be changed at runtime by
  admins with `/config set`; staff roles, cooldowns and HTTP settings only in this file.

### Log channels

The logging module posts to three channels and stores every event in the database for
`logging.retention_days` (90 by default); a task deletes older events every 6 hours.

| Key | What is logged |
| --- | --- |
| `channels.message_log` | Message edits (before and after) and deletions (author, channel, attachments). Bulk deletions come as a `.txt` file. |
| `channels.member_log` | Joins (with account age; accounts under 7 days are flagged), leaves, nickname and role changes, timeouts |
| `channels.server_log` | Channels and roles created, deleted or changed, permission changes, new webhooks, integrations and bots added |

Set the channel IDs in `config.yaml` or at runtime with `/config set channels.message_log
#channel`; `null` (or `/config set ... none`) turns that log off, while events are still
stored. Give the bot **View Audit Log** so server and member log entries show who made the
change, and keep the log channels visible only to staff.

```yaml
logging:
  ignore_bots: true          # skip messages and member events of bots (bot additions are still logged)
  ignored_channels: []       # channel or category IDs; threads inside them are skipped too
  retention_days: 90
```

Only messages in the bot's cache (by default the last 1000 messages it has seen since it
started) can be logged when deleted or edited. These options are read from `config.yaml`
at startup and cannot be changed with `/config`.

### Moderation

All moderation commands need the **moderator** staff level and reply only to the moderator
(ephemeral). Every action gets a numbered case, is posted to `channels.mod_log` and, for
warnings, timeouts, kicks and bans, is sent to the member by DM together with
`moderation.appeal_message` (by default: appeal through a ticket). A reason is required.
The usual role hierarchy applies: nobody can act on themselves, the bot, the server owner
or a member whose highest role is not below their own (and the bot's).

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
| `/purge amount [user] [bots] [links] [attachments]` | Delete up to 100 recent messages in this channel, optionally only matching ones (pinned and older than 14 days are kept) |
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
overwrite (or its absence), so unlocking restores the permissions exactly. Channels those
roles cannot see (staff channels) are not touched, and categories are skipped. Staff roles
without their own Send Messages overwrite are locked out of public channels too; slash
commands keep working. If some overwrites cannot be restored, run `/unlockdown` again.
Other modules can trigger a lockdown through the service:
`get_moderation(bot).lockdown(guild, reason=...)` from `bot.cogs.moderation`.

The settings above are read from `config.yaml` at startup. The old
`thresholds.warns_before_timeout` key is still accepted but ignored.

Staff levels: members with a `roles.board` role (and the server owner) are **admin**
(`/config`, `/module`); members with a `roles.moderators` role are **moderator**.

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
docker compose up -d --build
docker compose logs -f
```

The container runs as a non-root user (UID 10001) with a read-only filesystem; only
`./data` (the SQLite database) is writable. On Linux, make `data/` writable for that user:
`sudo chown 10001:10001 data`. No ports are exposed. Migrations run on container start.

## Development

```sh
uv sync
uv run pre-commit install         # ruff, ruff-format, gitleaks on each commit
uv run ruff check . && uv run ruff format --check .
uv run pytest
uv run bandit -c pyproject.toml -r bot
```

CI (GitHub Actions) runs ruff, pytest, bandit, pip-audit and gitleaks on every push and
pull request.

See [CLAUDE.md](CLAUDE.md) for project rules and how to add a new module (cog).

## Security

See [SECURITY.md](SECURITY.md) for how to report vulnerabilities.
