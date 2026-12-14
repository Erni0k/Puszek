# Development

Puszek uses Python 3.12, discord.py 2, SQLAlchemy 2 with SQLite, Alembic and pydantic. Dependencies
are managed with [uv](https://docs.astral.sh/uv/).

## Checks

```sh
uv sync
uv run pre-commit install
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run bandit -c pyproject.toml -r bot
```

CI runs them on every push and pull request, together with pip-audit and gitleaks. Other workflows
build the bot and backup images and this site. They publish from `main`, and the images also from
`v*` tags.

## Structure

| Path | Contents |
| --- | --- |
| `bot/core/` | Permissions, settings, errors, log channels and the HTTP client, shared by all modules |
| `bot/cogs/` | One package per module, loaded at startup |
| `bot/db/migrations/` | Alembic migrations, one branch per module |
| `bot/tools/` | The invite and bootstrap scripts |
| `tests/` | Tests, none of which connect to Discord |
| `backup/` | The backup container |
| `docs/` | This site |

[CLAUDE.md](../CLAUDE.md) has the rules for the code and the steps for adding a module.
[GLOSSARY.md](../GLOSSARY.md) defines the terms.

## This site

```sh
uv run --group docs python -m mkdocs serve
```

The commands and settings come from the code through
[tools/mkdocs_hooks.py](../tools/mkdocs_hooks.py), so a new command appears without editing a page.
A push to `main` publishes the site.

## Security problems

Do not open a public issue. [SECURITY.md](../SECURITY.md) says how to report them.
