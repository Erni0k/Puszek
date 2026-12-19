# Web panel

The bot can serve a web panel for the board and the moderators. The panel is off by default.
With `panel.enabled: false` the bot does not listen on any port.

This page covers the server side: login, sessions and the API. The frontend is a separate
React app in `panel/`. The bot serves its build from `panel.static_dir`.

## Who can log in

People log in with their Discord account through OAuth2 with the `identify` scope only. The
panel has no passwords of its own.

- **Board.** Members with a `roles.board` role and the server owner can read and change.
- **Moderators.** Members with a `roles.moderators` role can only read.
- **Everyone else** gets an error at login.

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

The database stores only SHA-256 hashes of the session and CSRF tokens.

## Protection

- **CSRF.** Every request other than GET and HEAD needs the `X-CSRF-Token` header from
  `/api/me`, an `Origin` header equal to `panel.public_url` and `Content-Type:
  application/json`.
- **Headers.** Every response gets a strict Content Security Policy, HSTS,
  `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`. `/api` and `/auth` get
  `Cache-Control: no-store`.
- **Rate limits.** 10 requests per minute per client address for `/auth/login` and for
  `/auth/callback`, and 60 API requests per minute per session.
- **Module state.** `/module disable panel` makes every route except `/api/health` answer 503.
  The server keeps running until restart.
- **Logs.** The panel writes no access log, because the callback URL carries the login code.
  Logins and logouts go to the `panel_audit` table. Changes made in the panel go to the same
  table and to `channels.mod_log`.

## API

| Route | Who | Answer |
| --- | --- | --- |
| `GET /api/health` | anyone | `{"status": "ok"}` |
| `GET /api/me` | moderator | `id`, `name`, `avatar`, `level` (`moderator` or `admin`), `csrf_token` |
| `GET /api/status` | moderator | `version`, `started_at`, `uptime_seconds`, `latency_ms`, `member_count`, `modules` (`name`, `enabled`, `protected`) |
| `GET /auth/login` | anyone | redirect to Discord |
| `GET /auth/callback` | anyone | redirect to `/` with the session cookie |
| `POST /auth/logout` | session | `{"status": "logged_out"}` |

Discord IDs are strings. Errors are JSON: `{"error": "...", "error_id": null}`. For an
unexpected error, `error_id` holds the ID that also appears in `channels.bot_errors` and in
the bot's log. Other paths outside `/api` and `/auth` serve files from `panel.static_dir`, or
its `index.html` for unknown paths.

## Setup

### 1. OAuth2 in the Developer Portal

1. Open the bot's application in the [Developer Portal](https://discord.com/developers/applications)
   and go to **OAuth2**.
2. Under **Redirects**, add `<public_url>/auth/callback`, for example
   `https://puszek.example.ts.net/auth/callback`. It must match `panel.public_url` exactly.
3. Copy the **Client Secret** (reset it if you do not have it) into `.env` as
   `PANEL_CLIENT_SECRET`. The client ID is the application ID, and the bot reads it from
   Discord.

The client secret is as sensitive as the bot token. Rotate it in the same place if it leaks.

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

Tailscale Funnel gives the host a public `https://<name>.ts.net` address and forwards it to
the local port. Run on the host:

```sh
tailscale funnel --bg 8080
```

Funnel makes the panel public, so the login and the staff check are the only protection.

**Docker.** Inside a container, set `panel.host: "0.0.0.0"` and publish the port on the host's
loopback address only. Add this under the `puszek` service in `docker-compose.yml`:

```yaml
    ports:
      - "127.0.0.1:8080:8080"
```

### 4. Client address behind the proxy

Rate limits for login use the client address. Behind Funnel every request comes from the local
proxy, so all visitors share one limit. With `panel.trusted_proxy: true` the bot reads the
address from the `panel.client_ip_header` header instead and uses its last entry, the one the
proxy added.

Tailscale's documentation does not say which header Funnel uses for the client address. The
default is `X-Forwarded-For`. Before you turn `trusted_proxy` on, check what reaches the bot.
Turn it on only when nothing but the proxy can reach the port, because anyone who can connect
directly can set the header.
