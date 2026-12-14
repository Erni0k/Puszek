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
  | `TICKET_HASH_SALT` | no | empty (anonymous ticket reports off) |
  | `NVD_API_KEY` | no | empty (`/cve` limited to 5 NVD requests per 30 s) |
  | `HEARTBEAT_URL` | no | empty (no uptime pings; see [DEPLOYMENT.md](DEPLOYMENT.md#6-uptime-alerts)) |

- `config.yaml` holds channel IDs (including log channels), board and moderator roles,
  thresholds, cooldowns, the time zone and the outgoing HTTP domain allowlist. Copy from
  [config.example.yaml](../config.example.yaml). Unknown keys and invalid IDs are rejected at
  startup. Channels (including `channels.alerts`), the member and newcomer roles,
  thresholds, messages, `onboarding.quarantine_days` and `starboard.threshold` can be
  changed at runtime by admins with `/config set`; staff roles, cooldowns and HTTP settings only in this file.

  Outgoing HTTP is limited to `http.allowed_domains`. The default list has
  `raw.githubusercontent.com` for the automod phishing domain list, `www.cisa.gov` for
  the KEV catalog, `services.nvd.nist.gov` for `/cve` and the hosts of the default RSS
  feeds.

## Settings for `/config set`

An admin can change these settings on Discord without a restart. The bot stores the change in
the database, and it takes precedence over `config.yaml`. `/config reset` goes back to the value
in the file. For a channel or role, type a mention or an ID, or `none` to clear it.

<!-- generated: settings -->

## Full `config.yaml` example

This is [config.example.yaml](../config.example.yaml) with every key and its default. Restart the
bot after changing `config.yaml`.

<!-- generated: config-example -->
