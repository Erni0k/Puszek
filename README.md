# Puszek

Discord bot for a student cybersecurity club. It replaces MEE6 and Carl-bot with one
self-hosted bot for one server: moderation, automod, anti-raid, logs, onboarding, role panels,
tickets, events, polls, suggestions and security news.

**Documentation: <https://erni0k.github.io/Puszek/>**

- [Getting started](https://erni0k.github.io/Puszek/getting-started/)
- [Commands](https://erni0k.github.io/Puszek/commands/)
- [Modules](https://erni0k.github.io/Puszek/modules/)
- [Configuration](https://erni0k.github.io/Puszek/configuration/)
- [Deployment](https://erni0k.github.io/Puszek/DEPLOYMENT/)

## Quick start

You need [uv](https://docs.astral.sh/uv/) and a Discord application with the Server Members and
Message Content intents. [Getting started](https://erni0k.github.io/Puszek/getting-started/)
explains how to create it and invite the bot.

```sh
uv sync
cp .env.example .env                  # fill in DISCORD_TOKEN and GUILD_ID
cp config.example.yaml config.yaml
uv run alembic upgrade heads
uv run python -m bot.main
```

To run the bot all the time, use Docker and follow the
[deployment guide](https://erni0k.github.io/Puszek/DEPLOYMENT/).

## Development

```sh
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

[CLAUDE.md](CLAUDE.md) has the project rules and the steps for adding a module.

## Security

Report vulnerabilities as described in [SECURITY.md](SECURITY.md), not in a public issue.
