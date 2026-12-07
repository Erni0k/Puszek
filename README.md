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
| Manage Messages | moderation, automod, starboard |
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
