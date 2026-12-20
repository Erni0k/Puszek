# Web panel

The bot can serve a web panel for the board and the moderators. The panel is off by default.
With `panel.enabled: false` the bot does not listen on any port.

This page covers login, sessions, the API and the frontend. The frontend is a separate
React app in `panel/`. The bot serves its build from `panel.static_dir`.

## Who can log in

People log in with their Discord account through OAuth2 with the `identify` scope only. The
panel has no passwords of its own.

- **Board.** Members with a `roles.board` role and the server owner can read and change.
- **Moderators.** Members with a `roles.moderators` role can only read.
- **Everyone else** is sent back to the login page with "Only moderators and the board can use
  the panel."

The bot checks the staff level on every request. If someone leaves the server or loses the
staff role, their next request fails and all their panel sessions end.
Until the bot has connected and loaded the member list after a start, the API answers 503.

## How login works

1. `GET /auth/login` sends the browser to Discord. The request carries a random `state` and
   a PKCE challenge (S256). The `state` works once and expires after 10 minutes. A short-lived
   cookie ties it to the browser that started the login.
2. Discord sends the browser back to `GET /auth/callback`. The bot exchanges the code for a
   token, reads the user's ID from `/users/@me` and drops the token. It never stores the
   Discord token.
3. The bot creates a session and sets the `__Host-puszek_session` cookie with HttpOnly, Secure
   and SameSite=Lax. The session lasts `panel.session_hours` (default 8). One person can have at
   most 5 sessions, and a new login ends the oldest. A login also ends the session the browser
   had before. `POST /auth/logout` ends the current session.

The database stores only SHA-256 hashes of the session and CSRF tokens. The bot deletes
expired sessions every hour. `python -m bot.tools.panel_sessions --revoke-all` ends every
session at once (see [DEPLOYMENT.md](../DEPLOYMENT.md#panel-client-secret-and-sessions)).

### Failed logins

When a login fails, `/auth/login` or `/auth/callback` sends the browser to
`/login?error=<code>`. The login page shows a fixed text for each code and ignores any other
value, so nothing from the request reaches the page.

| Code | Reason |
| --- | --- |
| `expired` | the `state` is unknown, used or older than 10 minutes |
| `browser` | the login cookie is missing or from another browser |
| `cancelled` | the user cancelled on Discord |
| `discord` | Discord refused the code or could not be reached |
| `no_access` | the account has no staff role on the server, or is not on it |
| `rate_limited` | more than 10 attempts in a minute from one address |
| `unavailable` | the bot is not connected yet, the panel module is disabled, the login is not configured or too many logins are in progress |
| `failed` | an unexpected error; it is reported to `channels.bot_errors` |

The bot logs each failure as `Panel login failed: <code>`, with no user ID, address, code or
token. Refusals by the rate limit (`rate_limited`) are not logged, so a flood cannot fill the
log.

## Protection

- **CSRF.** Every request other than GET and HEAD needs the `X-CSRF-Token` header from
  `/api/me`, an `Origin` header equal to `panel.public_url` and `Content-Type:
  application/json`.
- **Headers.** Every response gets a strict Content Security Policy, HSTS,
  `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`. `/api` and `/auth` get
  `Cache-Control: no-store`.
- **Rate limits.** 10 requests per minute per client address for `/auth/login` and for
  `/auth/callback`, 300 requests per minute per client address for `/api`, and 60 API
  requests per minute per session. An IPv6 address counts with its whole /64 block.
- **Module state.** `/module disable panel` makes every `/api` route except `/api/health`
  answer 503. The login routes send the browser to the login page with `unavailable`.
  The server keeps running until restart.
- **Logs.** The panel writes no access log, because the callback URL carries the login code.
  Logins and logouts go to the `panel_audit` table, failed logins to the bot's log (see above).
  Changes made in the panel go to `panel_audit` and to `channels.mod_log`. If the table cannot
  take an entry, the change still stands and the client gets its answer. The error goes to
  `channels.bot_errors`, and the post in `mod_log` says that the entry is missing.

## API

| Route | Who | Answer |
| --- | --- | --- |
| `GET /api/health` | anyone | `{"status": "ok"}` |
| `GET /api/me` | moderator | `id`, `name`, `avatar`, `level` (`moderator` or `admin`), `csrf_token`, `server` (`name`, and `icon`: a Discord CDN address or `null`) |
| `GET /api/status` | moderator | `version`, `started_at`, `uptime_seconds`, `latency_ms`, `member_count`, `modules` (`name`, `enabled`, `protected`) |
| `GET /auth/login` | anyone | redirect to Discord |
| `GET /auth/callback` | anyone | redirect to `/` with the session cookie, or to `/login?error=<code>` |
| `POST /auth/logout` | session | `{"status": "logged_out"}` |

Discord IDs are strings. Errors are JSON: `{"error": "...", "error_id": null}`. For an
unexpected error, `error_id` holds the ID that also appears in `channels.bot_errors` and in
the bot's log. A refused request answers 400. Two refusals have their own codes: 409 when a
setting changed in the meantime, and 403 when the rules about who may act on whom forbid it.
Other paths outside `/api` and `/auth` serve files from `panel.static_dir`. A missing file,
one whose last path part has a dot such as `/assets/index-1a2b.js`, answers 404. Any other
unknown path gets `index.html`, and the frontend shows its own page for it.

## Setup

### 1. OAuth2 in the Developer Portal

1. Open the bot's application in the [Developer Portal](https://discord.com/developers/applications)
   and go to **OAuth2**.
2. Under **Redirects**, add `<public_url>/auth/callback`, for example
   `https://puszek.example.ts.net/auth/callback`. It must match `panel.public_url` exactly.
3. Copy the **Client Secret** (reset it if you do not have it) into `.env` as
   `PANEL_CLIENT_SECRET`. The client ID is the application ID, and the bot reads it from
   Discord.

The client secret is as sensitive as the bot token. If it leaks, follow
[DEPLOYMENT.md](../DEPLOYMENT.md#panel-client-secret-and-sessions).

### 2. `config.yaml`

```yaml
panel:
  enabled: true
  host: "127.0.0.1"
  port: 8080
  public_url: "https://puszek.example.ts.net"
  session_hours: 8
  static_dir: "panel/dist"
  trusted_proxy: false
  client_ip_header: "X-Forwarded-For"
http:
  allowed_domains:
    - discord.com
    # ... the other domains
```

`discord.com` must be in `http.allowed_domains`, or the panel does not start. It is on the
default list. If `PANEL_CLIENT_SECRET` is missing or the port is taken, the bot logs an error
and runs without the panel.

### 3. Tailscale Funnel

Tailscale Funnel gives the panel a public `https://<name>.ts.net` address and forwards it to the
bot. With Docker, the `panel` Compose profile runs Tailscale in its own container. The setup is
in [DEPLOYMENT.md](../DEPLOYMENT.md#11-web-panel).

Without Docker, keep `panel.host: "127.0.0.1"` and run on the host:

```sh
tailscale funnel --bg 8080
```

Funnel makes the panel public, so the login and the staff check are the only protection.

### 4. Client address behind the proxy

Rate limits for login use the client address. Behind Funnel every request comes from the
proxy, so all visitors would share one limit. With `panel.trusted_proxy: true` the bot reads
the address from the `panel.client_ip_header` header instead and uses its last entry.

Funnel sets `X-Forwarded-For` to the visitor's address and replaces any value the visitor
sent. The [Serve documentation](https://tailscale.com/kb/1312/serve) lists only the identity
headers, which Funnel traffic does not get. The forwarding headers are set in
`addProxyForwardedHeaders` in Tailscale's `ipn/ipnlocal/serve.go`. So behind Funnel use
`trusted_proxy: true` with the default `client_ip_header: "X-Forwarded-For"`.

Turn it on only when nothing but the proxy can reach the port, because anyone who can connect
directly can set the header. In Docker the port is open only inside the Compose network.
Without Docker, other programs on the host can reach `127.0.0.1:8080`.

## Frontend

The frontend in `panel/` is a React app written in TypeScript and built with Vite. It has
these pages:

- **Login.** A button that opens `/auth/login`, and the text for a failed login.
- **Status.** The data from `/api/status`: version, uptime, latency, member count and the
  state of each module.
- **No access.** Shown when the API answers 403.

The header shows the server's name and icon. The menu shows only the pages the user's level allows. Each page and its level are listed in
`panel/src/routes.ts`. All requests go through `panel/src/api/client.ts`. On 401 it opens the
login page. A 403 from `/api/me` opens the no-access page. After a 403 from any other route,
for example a missing level or an old CSRF token, the client asks `/api/me` again: that loads
a fresh token or opens the right page. Errors show the message and the `error_id`.
The panel shows names and other Discord data as text only. ESLint rejects
`dangerouslySetInnerHTML` and `innerHTML`.

The Docker image builds the frontend and puts it in `/app/panel/dist`, which is where the
default `static_dir` points. Without Docker, build it on the host:

```sh
cd panel
npm ci
npm run build
```

The bot checks for `static_dir` at start, so restart it after the first build.

### Local development

`npm run dev` starts the Vite dev server on port 5173. It forwards `/api` and `/auth` to the
bot on `http://localhost:8080` and reloads the page when a file changes.

Discord sends the login back to `public_url`, which must be an `https://` address. For a
local login:

1. Make a certificate for `localhost`, for example with `mkcert localhost`.
2. Set `panel.public_url: "https://localhost:5173"` in the bot's `config.yaml` and add
   `https://localhost:5173/auth/callback` under **Redirects** in the Developer Portal.
3. Start the bot, then start the dev server with the certificate:

   ```sh
   cd panel
   PANEL_DEV_CERT=localhost.pem PANEL_DEV_KEY=localhost-key.pem npm run dev
   ```

4. Open `https://localhost:5173`.

Before a commit, run `npm run lint`, `npm run typecheck`, `npm run test` and
`npm run build`. CI runs the same commands and `npm audit --audit-level=high`.

## Settings and modules

The panel can do what `/config` and `/module` do. Both use the same code in
`bot/core/administration.py`, so a value the command refuses is refused in the panel too.
Moderators see everything read only. The board can change it.

| Route | Who | Body | Answer |
| --- | --- | --- | --- |
| `GET /api/settings` | moderator | | `settings`: `key`, `section`, `type` (`channel`, `role`, `int`, `text`), `description`, `value`, `default`, `changed`, `nullable`, `minimum`, `maximum`, `max_length` |
| `PUT /api/settings/{key}` | admin | `value`, `previous` | the setting, as in the list |
| `DELETE /api/settings/{key}` | admin | `previous` | the setting after the reset to the `config.yaml` value |
| `GET /api/guild/channels` | moderator | | `channels`: `id`, `name`, `category`, `bot_can_post` |
| `GET /api/guild/roles` | moderator | | `roles`: `id`, `name`, `color`, `problem` |
| `GET /api/modules` | moderator | | `modules`: `name`, `enabled`, `protected` |
| `PUT /api/modules/{name}` | admin | `enabled` | `module`, `synced`, `message` |

- **Values.** Channel and role values are ID strings, numbers are numbers and text is text.
  `null` clears a channel or role.
- **Conflicts.** `previous` is the value the change is based on. If someone changed the
  setting since then, the answer is 409 and nothing changes. Load the settings again and
  retry.
- **Checks.** Channels must be text channels where the bot can view, send messages and embed
  links. Roles go through the same check as `/config`: no staff roles, no roles with
  elevated permissions and nothing at or above your highest role or the bot's. `problem` in
  `/api/guild/roles` says why a role cannot be used, or is `null`.
- **Modules.** `admin`, `system` and `panel` cannot be turned off from the panel. If Discord
  does not take the new command list, the state is still saved, `synced` is `false` and
  `message` says so. Sending the same state again retries the update (the Modules page shows a
  **Retry** button for it).
- **Log.** Every change goes to `panel_audit` and `channels.mod_log` with the value before
  and after. Text longer than 300 characters is cut in the log.

The **Settings** page groups the settings by section. Channels and roles are chosen from a
list, numbers and text are typed in. The page greys out choices the bot would refuse and
shows the reason. The **Modules** page has a switch for each module and asks before it changes
anything.

## Cases, logs and statistics

Moderators and the board can browse cases and logs and see statistics in the panel. Punishments
are still given only with commands on Discord. The only change the panel makes to a case is a
new reason.

### Pages

- **Cases.** A list of moderation cases, newest first, with filters for the person, the
  moderator, the type and a date range. **Find a member** searches the members the bot knows
  by name or ID and fills in the person. Click a case number to see the case and change its
  reason.
- **Logs.** Stored log events with filters for the log channel, the kind, the person, who did
  it, a date range and text in the event. A kind is an event name such as `message_delete`.
- **Statistics.** Totals for the last 7, 30, 90 or 365 days and charts by week.

### Changing a reason

The rules are the same as for `/case edit`. A moderator cannot change a case about themselves
or about someone whose highest role is not below theirs. A reason can have up to 500
characters, a note up to 1000. The moderation module must be enabled. The bot posts the
change to `channels.mod_log` twice: once as the case edit, once as a panel change. The panel
change is also stored in `panel_audit`.

### Which logs you see

The panel lists events only from the log channels whose history you can read on Discord
(**View Channel** and **Read Message History**). If you cannot open `#server-log` on the
server, you do not see its events in the panel either. Events from a log
channel that is not set in the config are hidden from everyone.

### Statistics

The statistics hold counts only, never names or IDs:

- cases by type, in total and by week,
- joins and leaves, from the `member_join` and `member_leave` events of the member log. They
  reach back only as far as `logging.retention_days`. Someone who cannot read the member log
  on Discord gets `null` instead and the panel hides them,
- rule acceptances from onboarding,
- events that took place or were cancelled, with their sign-ups and check-ins.

Weeks are counted back from now, so the last bar is always the last seven days.

### API

All routes need the moderator level. Lists take `page`, which starts at 1, and `page_size`,
from 1 to 100 with 25 as the default. Dates are ISO 8601: `since` is inclusive, `until` is exclusive and a date without
a time zone is UTC. An unknown or invalid parameter gives 400 with the names of the wrong
fields.

| Route | Parameters | Answer |
| --- | --- | --- |
| `GET /api/cases` | `user_id`, `moderator_id`, `action`, `since`, `until`, `page`, `page_size` | `items`, `total`, `page`, `page_size` |
| `GET /api/cases/{id}` | | one case |
| `PATCH /api/cases/{id}/reason` | body `{"reason": "..."}` | the changed case |
| `GET /api/members` | `query` (1 to 100 characters) | `members`: up to 20 with `id`, `name`, `display_name`, `avatar` |
| `GET /api/logs` | `log_channel`, `kind`, `subject_id`, `actor_id`, `text`, `since`, `until`, `page`, `page_size` | `items`, `total`, `page`, `page_size`, `channels` (the log channels you can see) |
| `GET /api/stats` | `days` (1 to 365, default 30) | `cases`, `joins`, `leaves`, `rules_accepted`, `events` (`held`, `cancelled`, `signups`, `check_ins`) and `weeks` |

A case has `id`, `action`, `user_id`, `user_name`, `moderator_id`, `moderator_name`,
`reason`, `duration_seconds`, `dm_sent`, `automatic`, `created_at`, `edited_by` and
`edited_at`. A log event has `id`, `kind`, `log_channel`, `channel_id`, `subject_id`,
`actor_id`, `content` and `created_at`. A changed reason that breaks the rules above gives 403
with the reason, the same text as the command.

## Events and announcements

The **Events** and **Announcements** pages do what the `/event` and `/announce` commands do.
They use the same code as the commands, so the checks and limits are the same.

- **Levels.** Each route needs the level of its command: moderator for the event list,
  creating and cancelling events; admin for the attendance list and for announcements. The
  panel reads the levels from the commands' `require_staff` checks.
- **Module state.** While `events` or `announcements` is disabled, its routes answer 503.
- **Time zone.** Times in requests are local times in the `timezone` from `config.yaml`,
  for example `2026-12-10T18:00` or `2026-12-10 18:00`. The default zone is `Europe/Warsaw`.
  The form shows the zone next to each time field. Answers carry each time twice: in UTC, as
  `start_at`, and as local text, as `start_local`.
- **Mentions.** An announcement can ping one role and nothing else: no `@everyone`, no users.
  The panel offers every role except `@everyone`. The bot and the person sending must both be
  able to post in the channel.
- **Preview.** `dry_run: true` returns the message without sending it. The preview shows the
  message text and the embed text exactly as the bot sends them, as plain text. Markdown and
  mentions are not rendered. Changing the form hides the preview, so a new preview is needed
  before sending.
- **Changes.** Creating and cancelling events, and posting, scheduling and cancelling
  announcements go to `panel_audit` and `channels.mod_log`.
- **Errors.** A refused request answers 400 with the same message the command would show.
  Invalid fields name the field but never repeat its value.

| Route | Who | Body or answer |
| --- | --- | --- |
| `GET /api/events` | moderator | `timezone`, `events` (upcoming and running), `channels` (where you and the bot can post), `voice_channels` |
| `POST /api/events` | moderator | `title`, `description`, `start`, `end` (full time or `HH:MM` on the start day), `location` or `voice_channel_id`, `channel_id` (empty: `channels.events`), `weekly`; answers the event |
| `DELETE /api/events/{id}` | moderator | `event`, `notified` (members told by DM) |
| `GET /api/events/{id}/attendance` | admin | `timezone`, `event`, `rows` with the CSV columns |
| `GET /api/events/{id}/attendance?format=csv` | admin | the CSV file from `/event attendance export` |
| `GET /api/announcements` | admin | `timezone`, `scheduled`, `channels`, `roles` |
| `POST /api/announcements` | admin | `channel_id`, `role_id`, `title` (up to 256), `content` (up to 4000), `send_at` (empty: now), `dry_run`; answers `status` (`preview`, `posted` or `scheduled`), `preview`, `message_url`, `scheduled` |
| `DELETE /api/announcements/{id}` | admin | the cancelled announcement |

An event has `id`, `title`, `description`, `location`, `voice_channel_id`, `channel_id`,
`start_at`, `end_at`, `start_local`, `end_local`, `weekly`, `status`, `signups` and
`message_url`. The preview has `channel_id`, `channel_name`, `role_id`, `role_name`,
`content`, `embed_title`, `embed_description`, `allowed_mentions`, `warning`, `send_at` and
`send_at_local`. `content` is the message text, which holds only the role mention.
`allowed_mentions` has `everyone`, `users` and `roles`.

The attendance file and its JSON have the columns `user_id`, `name`, `signed_up`,
`checked_in` and `checked_in_at`. `checked_in_at` is a local time. In the file, a name that starts with `=`, `+`,
`-`, `@`, a tab or a carriage return gets a leading `'`, so spreadsheet apps do not run it as
a formula. The **Download CSV** button is a plain link to the file: the session cookie goes
with it.
