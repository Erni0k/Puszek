# Puszek

Discord bot for a student cybersecurity club. It replaces MEE6 and Carl-bot with a single
self-hosted bot built for one server. See the
[documentation](https://erni0k.github.io/Puszek/) for all commands and modules.

Stack: Python 3.12, discord.py 2.x, SQLAlchemy 2 (async) with SQLite, Alembic,
pydantic-settings. Dependencies are managed with [uv](https://docs.astral.sh/uv/).

## Discord setup

[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) walks through the whole setup: the Developer
Portal, the host, backups and uptime alerts. In short:

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications),
   owned by a team, with **Public Bot** off.
2. Under **Bot, Privileged Gateway Intents** enable **Server Members Intent** and
   **Message Content Intent**. Presence intent is not needed.
3. Invite the bot with the link from `python -m bot.tools.invite APPLICATION_ID --guild-id
   SERVER_ID`. It has the scopes `bot` and `applications.commands` and the permissions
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
| `moderation` | Audit log entries (anti-nuke, security alerts) and bans |
| `guild_reactions` | Star reactions for the starboard |

### Permissions

The invite script builds the link from this list, kept in
[bot/core/required_permissions.py](bot/core/required_permissions.py). `--exclude MODULE`
leaves out permissions only unused modules need; `--native-automod` adds Manage Server.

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

The bot only works on the server set in `GUILD_ID` and leaves any other server it is added
to. Slash commands are registered only on that server.

## Documentation

The full documentation is at **<https://erni0k.github.io/Puszek/>**:

- [every command](https://erni0k.github.io/Puszek/commands/) with its options and required level;
- [every module](https://erni0k.github.io/Puszek/modules/) and how to set it up;
- [configuration](https://erni0k.github.io/Puszek/configuration/) in `.env`, `config.yaml` and
  with `/config`.

The pages are in [docs/](docs). The command, setting and permission lists are generated from
the code by [tools/mkdocs_hooks.py](tools/mkdocs_hooks.py). To preview the site, run
`uv run --group docs python -m mkdocs serve`.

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
docker compose up -d puszek
docker compose logs -f puszek
```

`docker compose` pulls the image from GHCR (amd64 and arm64); `docker compose build`
builds it from the checkout. The container runs as a non-root user (UID 10001) with a
read-only filesystem, no capabilities and at most 512 MB of memory; only `./data` (the SQLite database) is writable. On Linux, make
`data/` writable for that user: `sudo chown 10001:10001 data`. No ports are exposed.
Migrations run on container start.

The `backup` service makes encrypted off-site backups and needs `backup.env`. Production
setup, the bootstrap script for log channels and roles, updates and token rotation are in
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md); moving over from MEE6 and Carl-bot is in
[docs/MIGRATION.md](docs/MIGRATION.md).

## Development

```sh
uv sync
uv run pre-commit install         # ruff, ruff-format, gitleaks on each commit
uv run ruff check . && uv run ruff format --check .
uv run pytest
uv run bandit -c pyproject.toml -r bot
```

CI (GitHub Actions) runs ruff, pytest, bandit, pip-audit and gitleaks on every push and
pull request. A second workflow builds the bot and backup images for amd64 and arm64 and
publishes them to GHCR from `main` and from `v*` tags. A third one builds the documentation
site and publishes it to GitHub Pages from `main`.

See [CLAUDE.md](CLAUDE.md) for project rules and how to add a new module (cog).

## Security

See [SECURITY.md](SECURITY.md) for how to report vulnerabilities.
[docs/SECURITY-REVIEW.md](docs/SECURITY-REVIEW.md) lists the findings of the last security
review, the accepted risks and a pentest checklist for club members.
