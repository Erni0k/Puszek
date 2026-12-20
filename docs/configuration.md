# Configuration

Two files, both ignored by git:

- `.env` holds secrets and deployment settings. Copy from [.env.example](../.env.example).

  | Variable | Required | Default |
  | --- | --- | --- |
  | `DISCORD_TOKEN` | yes | |
  | `GUILD_ID` | yes | |
  | `DATABASE_URL` | no | `sqlite+aiosqlite:///data/puszek.db` |
  | `LOG_LEVEL` | no | `INFO` |
  | `CONFIG_PATH` | no | `config.yaml` |
  | `NVD_API_KEY` | no | empty (`/cve` limited to 5 NVD requests per 30 s) |
  | `HEARTBEAT_URL` | no | empty (no uptime pings; see [DEPLOYMENT.md](DEPLOYMENT.md#6-uptime-alerts)) |
  | `PANEL_CLIENT_SECRET` | with `panel.enabled` | empty (no web panel; see [Web panel](modules/panel.md)) |
  | `PUSZEK_TAG` | no | empty (the web panel shows the package version) |

- `config.yaml` holds channel IDs (including log channels), board and moderator roles,
  thresholds, cooldowns, the time zone and the outgoing HTTP domain allowlist. Copy from
  [config.example.yaml](../config.example.yaml). Unknown keys and invalid IDs are rejected at
  startup. Channels (including `channels.alerts`), the member and newcomer roles,
  thresholds, messages and `onboarding.quarantine_days` can be
  changed at runtime by admins with `/config set`; staff roles, cooldowns and HTTP settings only in this file.

  Outgoing HTTP is limited to `http.allowed_domains`. The default list has
  `raw.githubusercontent.com` for the automod phishing domain list, `www.cisa.gov` for
  the KEV catalog, `services.nvd.nist.gov` for `/cve`, `discord.com` for the web panel login
  and the hosts of the default RSS feeds.

  `panel` configures the [web panel](modules/panel.md): `enabled` (default `false`), `host`,
  `port` (8080), `public_url`, `session_hours` (8), `static_dir` (`panel/dist`),
  `trusted_proxy` (`false`) and `client_ip_header` (`X-Forwarded-For`). Behind Tailscale Funnel
  in Docker, set `host: "0.0.0.0"` and `trusted_proxy: true` (see
  [DEPLOYMENT.md](DEPLOYMENT.md#11-web-panel)). They can be changed only in this file.

## Settings for `/config set`

An admin can change these settings on Discord without a restart. The bot stores the change in
the database, and it takes precedence over `config.yaml`. `/config reset` goes back to the value
in the file. For a channel or role, type a mention or an ID, or `none` to clear it.

<!-- generated: settings -->

## Full `config.yaml` example

This is [config.example.yaml](../config.example.yaml) with every key and its default. Restart the
bot after changing `config.yaml`.

<!-- generated: config-example -->
