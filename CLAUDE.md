# CLAUDE.md

Guidance for working in this repository. These rules apply to the whole repo.

## Project rules

- Code, comments, README, documentation, commit messages and PR descriptions are in English.
  The only exception is `docs/member-guide-pl.md`, the Polish version of `docs/member-guide.md`.
  Change both together.
- Commit messages are short and simple, e.g. `Add project skeleton`. No long descriptions.
- Never add AI as an author or co-author anywhere: no `Co-Authored-By` trailers, no
  "Generated with" lines, no entries in metadata.
- Secrets live only in `.env`. Never in the repo, in logs or in bot responses.
- The bot never gets the Administrator permission. No eval/exec/shell commands, ever.
- Every module is a separate cog in `bot/cogs/` with its own database migration and tests.

## Agent skills

Skills in `.claude/skills/` are part of the repo (sources and licenses in
`.claude/skills/README.md`). Use them at the end of every task:

- Before the last commit: `/deslop` on the branch's code and `/unslop` on README and docs.
- After the task, in a new session: a refinement check with
  `/thermo-nuclear-code-quality-review` and `/improve-codebase-architecture`.

## Stack

Python 3.12, discord.py 2.x, SQLAlchemy 2 (async) + aiosqlite, Alembic, aiohttp,
pydantic-settings, PyYAML, feedparser. Dependencies are managed with `uv`.

## Structure

```
bot/
  main.py           entry point (python -m bot.main)
  config.py         Settings (env) and BotConfig (config.yaml), both validated
  core/bot.py       PuszekBot: intents, allowed mentions, cog autoload, home-guild lock
  core/tree.py      command tree: global checks (home guild, module enabled, cooldown)
  core/permissions.py  staff levels, require_staff, can_act_on
  core/required_permissions.py  Discord permissions the bot is invited with, per module
  core/cooldowns.py per-user rate limits, CooldownView and CooldownLayout base classes
  core/clicks.py    database transaction for buttons that add one row per user
  core/errors.py    error types and the global error handler
  core/modlog.py    ModLog: posting to log channels
  core/http.py      shared HTTPS client with domain allowlist
  core/settings.py  runtime settings (/config) stored in core_settings
  core/administration.py  changing settings and module states, shared by /config, /module and the panel
  core/modules.py   module enable/disable state (core_module_state)
  core/models.py    core tables
  core/logging.py   logging setup with secret redaction
  cogs/             one package per module, loaded automatically
  cogs/panel/       web panel backend (aiohttp.web in the bot process): Discord OAuth2 login,
                    sessions, CSRF, rate limits, JSON API under /api, audit log (record_change)
  db/base.py        SQLAlchemy Base, engine and session factory
  db/migrations/    Alembic environment; all revisions in versions/
  tools/            command-line tools: invite (invite link), bootstrap (log channels, roles),
                    check_config (validates .env and config.yaml before migrations),
                    panel_sessions (ends web panel sessions)
  utils/            shared helpers (embeds.py: house-style embeds with escaping;
                    cards.py: replies built from layout components, same escaping;
                    secrets.py: secret detection and redaction;
                    coalesce.py: merging bursts of message refreshes;
                    channels.py: matching channels against configured IDs)
tests/              pytest; cog tests in tests/cogs/, saved responses in tests/fixtures/
panel/              web panel frontend (Vite, React, TypeScript); src/routes.ts lists the pages,
                    src/api/client.ts is the only module that calls the bot
backup/             backup container (SQLite copy, age encryption, rclone upload)
deploy/tailscale/   Tailscale Serve and Funnel config for the web panel (Compose profile "panel")
docs/               documentation site (MkDocs, mkdocs.yml), one page per module in modules/
tools/              mkdocs_hooks.py: generates the command and setting lists from the code
docs/SPEC.md        module list and priorities
docs/DEPLOYMENT.md  deployment, backups, updates, token rotation
docs/MIGRATION.md   moving over from MEE6 and Carl-bot
docs/SECURITY-REVIEW.md  security findings, accepted risks, pentest checklist
```

## Commands

```
uv sync                         # install deps
uv run ruff check . && uv run ruff format --check .
uv run pytest
uv run bandit -c pyproject.toml -r bot
uv run alembic upgrade heads    # apply migrations
uv run --group docs python -m mkdocs build --strict  # build the documentation site
uv run python -m bot.main       # run the bot

cd panel                        # web panel frontend
npm ci
npm run lint && npm run typecheck && npm run test
npm run build                   # writes panel/dist, served by the bot
npm run dev                     # dev server, proxies /api and /auth to localhost:8080
```

## Adding a cog

1. Create `bot/cogs/<name>/` with:
   - `__init__.py` exposing `async def setup(bot)` that calls `bot.add_cog(...)`.
   - `cog.py` with the `commands.Cog` subclass. Use `app_commands` (slash commands).
   - `models.py` (if the cog stores data) with models on `bot.db.base.Base`.
     Prefix table names with the cog name, e.g. `moderation_cases`.
2. Add a migration for the cog's tables:
   `uv run alembic revision --autogenerate -m "<name> initial" --head base --branch-label <name>`
   for the first revision, then `--head <name>@head` for later ones. Each cog keeps its
   own branch in `bot/db/migrations/versions/` (the core tables are on branch `core`).
   Review autogenerated files by hand and format them with ruff.
3. Add settings the cog needs to `BotConfig` in `bot/config.py` and to
   `config.example.yaml` (new fields need defaults so old configs stay valid).
4. Add tests in `tests/cogs/test_<name>.py`. Test logic without a Discord connection
   (mock `discord` objects; keep pure logic in plain functions).
5. Check permissions: use the narrowest Discord permissions possible. Add any new one to
   `REQUIRED_PERMISSIONS` in `bot/core/required_permissions.py` (the invite link is built
   from it) and to the table in `docs/permissions.md`. Restrict admin commands with role checks from
   `config.roles`.
6. Use `bot.db` (async session factory) for database access; never build SQL from strings.
7. Describe the module in `docs/modules/<name>.md` and add the page to `nav` in `mkdocs.yml`.
   Commands and options appear on the commands page by themselves.

Cogs are discovered automatically: any package or module in `bot/cogs/` not starting with
`_` is loaded on startup.

## Using the core

All modules use these instead of rolling their own. The bot object (`self.bot` in a cog)
exposes them.

- **Permissions.** Guard every staff command with
  `@require_staff(StaffLevel.MODERATOR)` or `@require_staff(StaffLevel.ADMIN)` from
  `bot.core.permissions`. Levels come from `roles.moderators` / `roles.board` in
  `config.yaml` (the server owner is always admin) and are checked on every call.
  `default_permissions` on a command only hides it in the UI; never rely on it.
  Before acting on a member (warn, timeout, kick, ban, role change) call
  `ensure_can_act_on(actor, target)` (raises a user-facing error) or `can_act_on(...)`.
  Before configuring a role the bot will hand out, check `role_assignment_problem(...)`. Check
  `bot_role_problem(...)` again each time the bot hands it out. Both take the role IDs to
  refuse: `staff_role_ids(roles)` for the member and newcomer roles, `reserved_role_ids(bot)`
  for all others.
- **Errors.** Raise `UserFacingError("Short message.")` for expected failures; the user
  gets it as an ephemeral reply. Let unexpected exceptions propagate: the global handler
  replies with a generic message and an error ID, logs the traceback and posts type and
  frames (no message, no arguments, no user data) to `channels.bot_errors`. Do not catch
  and swallow exceptions just to send your own error text. Validation helpers and stores
  raise `InvalidInputError` (a `UserFacingError` that is also a `ValueError`), so
  commands do not need to re-wrap them.
- **Cooldowns.** Every slash command already has a global per-user limit
  (`cooldowns.command_*`). Add `@user_cooldown(rate, per)` for expensive commands. Every
  `discord.ui.View` must subclass `CooldownView` (per-user button limit, module state
  check and the global error handler); call `super().interaction_check()` if you
  override it. Every `discord.ui.Modal` subclasses `ModuleModal` (the same checks and
  error handler) on the same terms. Autocomplete has its own limit and is off for users who
  may not run the command.
- **Module state.** Commands of a disabled module are blocked by the tree. Event
  listeners are not: start each listener with
  `if not self.bot.modules.is_enabled_for(self): return`. Change a state only with
  `bot.set_module_enabled(...)`, which also updates the command list on Discord.
- **Logging to channels.** Use `await self.bot.modlog.send(LogChannel.MOD, title=...,
  description=..., fields=[(name, value, inline)], user=member)`. Pass user content
  (message text, names, reasons) as plain strings: it is escaped. Wrap only bot-built
  text (mentions, code blocks) in `Trusted(...)`. It never pings and never raises.
- **Embeds.** Build replies with `bot.utils.embeds` (`info_embed`, `success_embed`,
  `warning_embed`, `error_embed`, `make_embed`); same escaping rules as ModLog.
- **Cards.** Replies with a richer layout or buttons inside the message use
  `bot.utils.cards`: `make_card` builds the card, the view subclasses `CooldownLayout` (the
  card version of `CooldownView`) and `send_card` replies with it. Mentions in a card can
  ping, so pass `allowed_mentions=NO_MENTIONS` when editing one. A card cannot be mixed with
  `content` or embeds and holds at most 4000 characters.
- **Settings.** Read config values that admins may change at runtime through
  `self.bot.settings_store.get("channels.welcome")`, not `self.bot.config`. To make a new
  value editable, add it to `BotConfig` and register it in `SPECS` in
  `bot/core/settings.py`. Never make staff roles, cooldowns or HTTP settings editable.
- **HTTP.** Use `await self.bot.web.get(url)` / `.post(...)`; never create your own
  `aiohttp` session. Only HTTPS to hosts in `http.allowed_domains` works (redirects are
  checked too); other URLs raise `DisallowedURLError`. Timeout is 10 s and bodies are
  capped at `http.max_response_bytes`. Add new domains to `config.example.yaml` and
  `docs/configuration.md`. Handle `HttpError`, `TimeoutError` and `aiohttp.ClientError`.
- **Database.** Use `async with self.bot.db() as session:` with ORM queries. Core tables
  (`core_settings`, `core_module_state`) belong to the core; do not write to them
  directly, use `settings_store` and `modules`. A button that adds one row per user uses
  `click_transaction(self.bot.db)` from `bot.core.clicks`, which answers double clicks.

## Security notes

- Global `AllowedMentions` blocks `@everyone` and role pings; do not override it unless a
  feature explicitly needs it (and then only for that message).
- The bot leaves any guild other than `GUILD_ID` and syncs commands only to that guild.
- Never log the token or print `Settings`; validation errors are reported without input
  values.
- Treat all user input (message content, URLs, feed data) as untrusted.
- `tests/test_security.py` checks these rules. A new command that any member may use must be
  added to `PUBLIC_COMMANDS` there.
