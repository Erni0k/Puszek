# Deploying Puszek

This guide takes a board member from nothing to a running bot with uptime alerts and
encrypted off-site backups. It works the same on a VPS, a Raspberry Pi or any other
machine with Docker. Moving over from MEE6 and Carl-bot is in [MIGRATION.md](MIGRATION.md).

Contents:

1. [What you need](#1-what-you-need)
2. [Discord application](#2-discord-application)
3. [Inviting the bot](#3-inviting-the-bot)
4. [Installing on the server](#4-installing-on-the-server)
5. [Log channels and roles](#5-log-channels-and-roles)
6. [Uptime alerts](#6-uptime-alerts)
7. [Backups](#7-backups)
8. [Updating and rolling back](#8-updating-and-rolling-back)
9. [Token leak: rotating the token](#9-token-leak-rotating-the-token)
10. [Images and CI](#10-images-and-ci)
11. [Web panel](#11-web-panel)

## 1. What you need

- **A host** that is always on:
  - a Linux VPS (1 vCPU and 1 GB RAM are enough), or
  - a Raspberry Pi 3B+, 4 or 5 with a **64-bit** OS (Raspberry Pi OS 64-bit or Ubuntu
    Server). 32-bit systems are not supported. Prefer an SSD over the SD card, and set up
    backups (section 7) in both cases;
  - or any other machine with Docker (amd64 or arm64).
- **Docker Engine with the Compose plugin.** On Debian, Ubuntu and Raspberry Pi OS:
  `curl -fsSL https://get.docker.com | sh`, then check `docker compose version`.
- **Accounts:** a Discord account with 2FA for every person with access, a free
  [Healthchecks.io](https://healthchecks.io) account (uptime alerts) and storage for
  backups somewhere other than the host (section 7).
- **A test server** on Discord for trying things before the club server (see
  [MIGRATION.md](MIGRATION.md)).

The bot opens no ports on the host. It only connects out to Discord and to the HTTPS hosts in
`http.allowed_domains`, so the host needs no firewall openings beyond SSH. The web panel
(section 11) is reached through Tailscale Funnel, which also only connects out.

## 2. Discord application

### 2.1 Team first, then the application

An application owned by one person's account is lost when that person leaves the club or
loses their account. Create a team and let the team own the application.

1. Every person who will have access turns on **two-factor authentication** in Discord
   (*User Settings, My Account, Enable Two-Factor Auth*). Whoever is on the team can
   take over the bot, so this is not optional.
2. Open the [Developer Portal](https://discord.com/developers/teams), **Teams, New
   Team**. Name it after the club.
3. **Invite 2-3 board members**, no more. Roles in the team:

   | Team role | Give to | Can |
   | --- | --- | --- |
   | Owner | one board member (the president) | everything, including deleting the app and transferring the team |
   | Admin | 1-2 other board members | manage the app, reset the token, manage members |
   | Developer / Read-only | nobody for now | |

   When the board changes, remove the old members and invite the new ones. The owner
   transfers ownership before leaving.
4. **Applications, New Application**, name it *Puszek* and choose the team as the owner.

For the test server create a second application, *Puszek (test)*, in the same team. It
gets its own token, so a leak of the test token does not touch the club server.

### 2.2 Bot settings

In the application:

1. **Installation**:
   - *Installation Contexts*: only **Guild Install** (untick *User Install*).
   - *Install Link*: **None**. The invite link comes from our script (section 3), with
     the exact permissions.
2. **Bot**:
   - **Public Bot: off.** Only team members can add it to a server. Discord refuses
     this while an install link is set, so set the install link to *None* first.
   - **Requires OAuth2 Code Grant: off.**
   - **Privileged Gateway Intents:** turn on **Server Members Intent** and **Message
     Content Intent**. Leave **Presence Intent** off. Without the two intents the bot
     fails to log in.
   - Optionally set the avatar and the name.
3. In **General Information**, copy the **Application ID**. It is not secret. The invite
   link needs it.
4. In **Bot**, click **Reset Token**. Copy the token once and put it straight into `.env`
   on the host (section 4). The token is the bot's password, so:
   - never paste it in Discord, in an issue, in a screenshot or in a chat with anyone;
   - never commit it; `.env` is in `.gitignore`;
   - if it leaks, follow section 9.

### 2.3 Server settings

On the club server (*Server Settings*):

- *Safety Setup, Permissions, Require 2FA for moderator actions*: **on**. Then staff
  without 2FA cannot ban, kick or delete messages, even if their account is taken over.
- In *Roles*, give the staff roles only what they use. Nobody needs Administrator for
  everyday moderation. Puszek's staff levels come from `roles.board` and
  `roles.moderators` in `config.yaml`, not from Discord permissions.

## 3. Inviting the bot

The invite link is generated from the list of permissions in
[`bot/core/required_permissions.py`](../bot/core/required_permissions.py). It never
includes Administrator. On any computer with Docker:

```sh
docker run --rm ghcr.io/erni0k/puszek python -m bot.tools.invite APPLICATION_ID --guild-id SERVER_ID
```

Or in a checkout of the repository: `uv run python -m bot.tools.invite APPLICATION_ID
--guild-id SERVER_ID`. `SERVER_ID` is the ID of the server (Developer Mode on, right click
on the server icon, *Copy Server ID*).

Options:

- `--exclude MODULE ...` leaves out permissions that only these modules need, for example
  `--exclude events roles` if you will not use them;
- `--native-automod` adds **Manage Server**, needed only with `automod.native.enabled: true`
  (syncing Discord AutoMod rules).

The script prints the permissions and the link. Open the link as a server owner or admin,
check the list on the Discord page and confirm. The [permissions page](permissions.md) says which
module needs which permission.

After inviting:

1. *Server Settings, Roles*: drag the **Puszek** role above every role it hands out
   (member, newcomer, roles on panels) and above the roles of members it moderates.
   Keep it below the board's roles.
2. Do not add permissions to the Puszek role by hand later. If a module needs more, the
   list in the code has them. Invite the bot again with a new link, which only updates the
   role's permissions.
3. Let the bot see the board's channels, or they are left out of the
   [structure backups](modules/antiraid.md) and cannot be restored. In each board channel
   (or its category), *Edit Channel, Permissions*: add the **Puszek** role and allow
   **View Channel** only. Then add the channel or category IDs to
   `logging.ignored_channels` in `config.yaml`, so their messages are not copied to
   `message_log`. The daily backup lists the IDs of channels the bot cannot see in
   `channels.alerts`.

The bot leaves any server whose ID is not `GUILD_ID`.

## 4. Installing on the server

All commands run on the host, as a user in the `docker` group. Paths below assume
`/opt/puszek`; any directory works.

### 4.1 Files

```sh
sudo git clone https://github.com/Erni0k/Puszek.git /opt/puszek
sudo chown -R "$USER" /opt/puszek
cd /opt/puszek
cp .env.example .env
cp config.example.yaml config.yaml
cp backup.env.example backup.env
chmod 600 .env backup.env
mkdir -p data
sudo chown 10001:10001 data
sudo chmod 700 data            # the database holds message logs and penalties
```

The containers run as user 10001 and can write only to `data/`. Without git, download
`docker-compose.yml`, `.env.example`, `config.example.yaml` and `backup.env.example` from
the repository into the directory instead.

If the repository or its packages are private, log in to GHCR once with a GitHub token
that has only the `read:packages` scope:
`docker login ghcr.io -u GITHUB_USER` (paste the token as the password).

### 4.2 `.env`

| Variable | Value |
| --- | --- |
| `DISCORD_TOKEN` | the token from section 2.2 |
| `GUILD_ID` | ID of the club server (or the test server) |
| `NVD_API_KEY` | optional, see [Feeds](modules/feeds.md) |
| `HEARTBEAT_URL` | ping URL from section 6 |
| `PUSZEK_TAG` | optional, pins the image version (section 8) |
| `PANEL_CLIENT_SECRET` | optional, for the [web panel](modules/panel.md) (section 11) |
| `COMPOSE_PROFILES` | optional, `panel` starts the web panel's Tailscale container (section 11) |

### 4.3 `config.yaml`

Fill in the board and moderator role IDs, the channel IDs and the time zone.
`config.example.yaml` and the [configuration page](configuration.md) describe each key. Section 5 creates the log channels
and roles for you if they do not exist yet.

### 4.4 Start

```sh
docker compose pull
docker compose up -d puszek
docker compose logs -f puszek
```

Wait for `Ready as Puszek#...`, then run `/ping` and `/status` on the server. Migrations
run on every start. The bot restarts on crashes and after a reboot (`restart:
unless-stopped`; Docker itself must start at boot: `sudo systemctl enable docker`).

`docker compose up -d` without a service name also starts the backup container, so set up
`backup.env` (section 7) first.

## 5. Log channels and roles

The bootstrap script creates the log channels (`mod_log`, `message_log`, `member_log`,
`server_log`, `bot_errors`, `alerts`) and roles (`board`, `moderators`, `member`,
`newcomer`) that `config.yaml` does not point to yet. By default it only shows what it
would do:

```sh
docker compose run --rm puszek python -m bot.tools.bootstrap
```

For each item it prints:

- `ok`: the ID in `config.yaml` exists on the server;
- `reuse`: not in the config, but a channel or role with the default name (for example
  `#mod-log`, `@Moderators`) exists, so that one is used;
- `create`: it will be created.

To create the missing ones:

```sh
docker compose run --rm puszek python -m bot.tools.bootstrap --apply
```

New log channels go into a `puszek-logs` category that `@everyone` cannot see. The board
and moderator roles can read it and only the bot can post. New roles have no permissions,
so set up their channel access yourself (see [Onboarding](modules/onboarding.md)). The script never
edits or deletes anything.

At the end it prints a YAML block with the IDs. Copy it into `config.yaml` (merging with
the `channels:` and `roles:` already there), then `docker compose restart puszek`.

The script reads `config.yaml` only. Channels set at runtime with `/config set` are not
seen, so run it before changing channels with `/config`.

## 6. Uptime alerts

The bot pings `HEARTBEAT_URL` every minute while it is connected to Discord. When the
pings stop (the host is down, the container crashed, the network is gone or the bot lost
its connection to Discord), the service sends an alert.

With [Healthchecks.io](https://healthchecks.io) (free plan):

1. **Add Check**, name *Puszek*. Schedule: **Period 1 minute, Grace time 4 minutes**.
   No ping for more than 5 minutes raises an alert.
2. In **Integrations**, add e-mail for 2-3 board members and, optionally, a Discord webhook
   to a staff channel. Webhooks work without the bot, so the alert arrives even when the
   bot is down. Send the alert somewhere people will notice it.
3. Copy the ping URL (`https://hc-ping.com/<uuid>`) into `HEARTBEAT_URL` in `.env` and
   run `docker compose up -d puszek`.
4. Within a minute the check turns green. Test the alert: `docker compose stop puszek`,
   wait 5 minutes, check that the alert arrived, then `docker compose start puszek`.

The ping URL is a secret (anyone who has it can keep the check green), so it is redacted
from logs like the token. The bot allows its host for outgoing HTTP, so do not add it to
`http.allowed_domains`.

Any service that accepts a "push" GET request works the same way, for example an
[Uptime Kuma](https://github.com/louislam/uptime-kuma) *Push* monitor with a 60 s
interval and 4 retries, hosted somewhere other than the bot's host.

## 7. Backups

The `backup` container makes a consistent copy of the SQLite database every day,
packs it together with the anti-raid structure backups (`data/backups`), encrypts it with
[age](https://age-encryption.org) and uploads it with [rclone](https://rclone.org) to
storage outside the host.

Only the **public** key is on the host. Someone who breaks into the host can read the
live database but cannot read older backups. If the host dies, you lose only the changes
made after the last backup.

### 7.1 Keys

On a board member's own computer (not on the host), with age installed (`apt install
age`, `brew install age`, `winget install FiloSottile.age`):

```sh
age-keygen -o puszek-backup.key
```

It prints `Public key: age1...`. Store `puszek-backup.key` in at least two places, for
example the board's password manager and an encrypted USB stick. **Without it no backup
can be restored.** Each person who restores backups can have their own key. List all public
keys, separated by spaces, in `AGE_RECIPIENTS`.

### 7.2 Storage

Any rclone remote works. Two common choices:

- **S3-compatible bucket** (Backblaze B2, Cloudflare R2, a university S3, ...). Create a
  bucket, for example `puszek-backups`, and an access key limited to that bucket. A key that
  can write but **not delete** is safer. With such a key, add a lifecycle rule to the bucket
  that removes files older than 30 days, and set `BACKUP_KEEP_DAYS=0`. Someone with access to the
  host then cannot wipe the backups.
- **SFTP** to another machine (a NAS, another VPS) with a user that can only write to one
  directory.

### 7.3 `backup.env`

| Variable | Value |
| --- | --- |
| `AGE_RECIPIENTS` | the `age1...` public key(s) |
| `BACKUP_REMOTE` | `offsite:<bucket or path>`, for example `offsite:puszek-backups` |
| `BACKUP_HOUR_UTC` | hour of the daily backup (default 2) |
| `BACKUP_KEEP_DAYS` | days to keep, `0` keeps everything (default 30) |
| `BACKUP_HEARTBEAT_URL` | optional: a second Healthchecks.io check (period 1 day, grace 2 hours) that alerts when a daily backup is missing |
| `RCLONE_CONFIG_OFFSITE_*` | the storage access, see the examples in `backup.env.example` |

Start it and make a first backup right away:

```sh
docker compose up -d backup
docker compose run --rm backup now
docker compose logs backup
```

`Uploaded puszek-20261214T020000Z.tar.gz.age (... bytes)` means it worked. Check the file
in the storage.

### 7.4 Restoring

On the computer with the private key, with rclone (or the storage's web console) and age:

1. Download the newest (or the chosen) file, `puszek-<date>.tar.gz.age`.
2. Decrypt and unpack it:

   ```sh
   age -d -i puszek-backup.key puszek-20261214T020000Z.tar.gz.age | tar -xz
   ```

   This gives `puszek/puszek.db` and, if there were any, the anti-raid structure backups
   in `puszek/structure/`.
3. Copy the database to the host: `scp puszek/puszek.db host:/opt/puszek/puszek.db.restore`.
4. On the host:

   ```sh
   cd /opt/puszek
   docker compose stop puszek
   mv data/puszek.db data/puszek.db.broken       # keep the old one until all is well
   mv puszek.db.restore data/puszek.db
   sudo chown 10001:10001 data/puszek.db
   docker compose start puszek
   docker compose logs -f puszek
   ```

   For a new host, follow section 4 first, then put the database in `data/` before the
   first start. Copy `puszek/structure/*` to `data/backups/` if you need the anti-raid
   backups too.
5. Check `/status`, `/case view` of a recent case and the role panels. Delete the
   decrypted copy on your computer when done.

Practise a restore on the test server once per semester, so that someone besides the
person who set it up knows how.

## 8. Updating and rolling back

GitHub Actions builds the images (section 10). `latest` is the newest `main`. Every commit
also has a `sha-<7 characters>` tag.

```sh
cd /opt/puszek
git pull                                  # new docker-compose.yml and example files
docker compose run --rm backup now        # backup before migrations
docker compose pull
docker compose up -d
docker compose logs -f puszek
```

Check `/status` (the version) and the log channels. New options in `config.example.yaml`
have defaults. Copy the ones you want into `config.yaml`.

The container checks `.env` and `config.yaml` before it changes the database. If the new
version rejects one of them, the log names the invalid keys and the database stays as it was.
Fix the file and run `docker compose up -d` again.

### Updating from a version with tickets

Tickets, suggestions, the starboard and tags were removed on 2026-12-16. The update deletes
their tables, including the ticket transcripts. Before you update:

1. Close every open ticket with **Close**.
2. Save the transcripts you still need from `tickets.archive_channel`.
3. Delete the old ticket threads or channels. The new version treats them like any other
   channel: edits and deletions go to `message_log`, and automod quotes messages in `mod_log`.
   Moderators can read both.
4. Delete the archive and report channels, or keep them visible only to the board. `/purge` no
   longer refuses them.
5. Make a backup with the command above.
6. Remove these keys from `config.yaml`: `tickets`, `knowledge`, `starboard`,
   `channels.suggestions` and `channels.starboard`. Remove `TICKET_HASH_SALT` from `.env`.

After the update, take **Manage Threads** away from the Puszek role. Backups made before the
update still contain the transcripts. The backup container deletes them after
`BACKUP_KEEP_DAYS` (30) days.

### Rolling back

To roll back, set `PUSZEK_TAG=sha-<previous commit>` in `.env` and run `docker compose up
-d`. If the update ran a database migration, the old version may not start on the new
schema. In that case, restore the backup made before the update (section 7.4). Remove `PUSZEK_TAG`
again to return to `latest`.

## 9. Token leak: rotating the token

A leaked token lets anyone act as the bot with all its permissions. Reset it at once. Any
team admin can do it.

1. **Reset the token:** Developer Portal, Puszek, **Bot, Reset Token** (2FA code).
   The old token stops working immediately and the bot goes offline.
2. **Put the new token in** `.env` on the host and recreate the container:

   ```sh
   docker compose up -d --force-recreate puszek
   docker compose logs -f puszek
   ```

3. **Check what happened** while the token was out:
   - *Server Settings, Audit Log*, filtered by the Puszek user: bans, kicks, deleted
     channels or roles, new webhooks, changed permissions;
   - Puszek's own alerts in `channels.alerts` and the `server_log` channel;
   - for damage to channels or roles: `/backup list` and `/backup restore` (server owner).
4. **Find how it leaked** (a commit, a screenshot, a paste, a shared file) and remove it
   there. Rewriting git history is not needed, because the old token no longer works.
5. **If the whole `.env` leaked**, rotate the rest too: a new NVD API key, a new
   Healthchecks check (it gets a new ping URL; delete the old check), the panel's client
   secret (below) and the storage keys in `backup.env`. If the host itself was broken into,
   rotate everything, including the Tailscale node (section 11.6), and rebuild the host from
   scratch.
6. **Tell the board** what happened and what was done.

### Panel client secret and sessions

If `PANEL_CLIENT_SECRET` leaked, or the database or a panel session cookie did:

1. Developer Portal, Puszek, **OAuth2, Reset Secret**. Put the new secret in `.env` as
   `PANEL_CLIENT_SECRET` and run `docker compose up -d --force-recreate puszek`. Logins with
   the old secret stop working.
2. End every panel session, so everyone has to log in again:

   ```sh
   docker compose run --rm puszek python -m bot.tools.panel_sessions --revoke-all
   ```

   It works while the bot runs. The panel checks the session on every request.
3. Check the `panel_audit` table and the "Panel change" posts in `channels.mod_log` for
   changes nobody on the board made.

A leaked bot token alone does not need these steps. Whoever holds the token can do more as the
bot than through the panel, so reset the token first.

Discord scans public GitHub repositories for tokens. If it finds one, it resets the token
and messages the team owner. The bot is then offline until step 2.

## 10. Images and CI

[`.github/workflows/image.yml`](../.github/workflows/image.yml) builds two images for
`linux/amd64` and `linux/arm64`:

| Image | From |
| --- | --- |
| `ghcr.io/erni0k/puszek` | [`Dockerfile`](../Dockerfile) |
| `ghcr.io/erni0k/puszek-backup` | [`backup/Dockerfile`](../backup/Dockerfile) |

- Pull requests: both images are built, nothing is published.
- Push to `main`: published as `latest` and `sha-<commit>`.
- Tag `v1.2.3`: published as `1.2.3` and `1.2`.

The workflow pulls Docker Hub images through `mirror.gcr.io`, because Docker Hub limits pulls from
GitHub's runners.

The workflow uses only the built-in `GITHUB_TOKEN`, so there are no other secrets to set.
The images contain no secrets. The bot's Dockerfile copies only `pyproject.toml`,
`uv.lock`, `alembic.ini`, `bot/` and the built web panel from `panel/`, and `.dockerignore`
keeps `.env`, `config.yaml`, `backup.env` and `data/` out of the build context. A separate
stage builds the panel with Node. The final image has no Node and holds only the built files
in `/app/panel/dist`. Secrets reach the containers only at
runtime, from `.env` and `backup.env` on the host.

New packages on GHCR may start as private. To pull without logging in, make them public
in *GitHub, Packages, puszek, Package settings*.

To build the images yourself (both architectures, without publishing):

```sh
docker buildx build --platform linux/amd64,linux/arm64 -t puszek:local .
docker buildx build --platform linux/amd64,linux/arm64 -t puszek-backup:local backup
```

On the host itself, `docker compose build` builds for the host's architecture from the
checkout.

## 11. Web panel

The [web panel](modules/panel.md) lets the board and the moderators use the bot in a browser.
It is optional and off by default. The bot serves it on port 8080 inside the Compose network,
and a `tailscale` container publishes it on the internet with
[Tailscale Funnel](https://tailscale.com/kb/1223/funnel) at `https://puszek.<tailnet>.ts.net`.
The host still opens no ports: Funnel connects out to Tailscale.

Funnel makes the panel public. The Discord login and the staff roles are the only protection,
see the [security review](SECURITY-REVIEW.md#accepted-risks).

### 11.1 OAuth2 in the Developer Portal

1. Open the bot's application, **OAuth2**.
2. Under **Redirects**, add `https://puszek.<tailnet>.ts.net/auth/callback`. Section 11.3 shows
   the exact name. It must match `panel.public_url` with `/auth/callback` added.
3. **Reset Secret**, copy it once and put it in `.env` as `PANEL_CLIENT_SECRET`. It is as
   sensitive as the bot token. If it leaks, follow section 9.

The panel asks Discord only for the `identify` scope.

### 11.2 Tailscale account, tag and ACL

Use a tailnet that the board controls, for example one created for the club. Its admins turn on
2FA.

1. In the [admin console](https://login.tailscale.com/admin/dns), **DNS**: turn on
   **MagicDNS** and **HTTPS Certificates**. Funnel needs both.
2. **Access controls**: add a tag for the panel and allow Funnel for that tag only:

   ```json
   "tagOwners": {
     "tag:puszek-panel": ["autogroup:admin"]
   },
   "nodeAttrs": [
     { "target": ["tag:puszek-panel"], "attr": ["funnel"] }
   ]
   ```

   Remove any other `funnel` entry in `nodeAttrs`, for example the one for
   `autogroup:member` that the admin console adds when Funnel is first turned on, so no other
   device can publish anything. The panel's node needs no access to other devices in the
   tailnet. Do not list `tag:puszek-panel` as a source in `acls` or `grants`, and replace the
   default rule that lets everything reach everything (`"src": ["*"]`, which includes tagged
   devices) with rules for your users, for example `"src": ["autogroup:member"]`.
3. **Settings, Keys, Generate auth key**: not reusable, not ephemeral, with the tag
   `tag:puszek-panel`. A tagged node has no key expiry, so it stays online.

### 11.3 Files on the host

```sh
cd /opt/puszek
cp tailscale.env.example tailscale.env
chmod 600 tailscale.env
sudo install -d -m 700 -o root -g root tailscale   # node state, holds the node's key
```

Put the auth key in `tailscale.env` as `TS_AUTHKEY`. The key is used once. After the first
start the node's identity lives in `tailscale/`. Keep that directory out of backups that leave
the host, or treat them like `.env`.

`deploy/tailscale/serve.json` tells Tailscale to accept HTTPS on port 443, forward it to
`http://puszek:8080` and allow Funnel for it. It is in the repository and needs no changes.

The node is called `puszek`. Its full name is `puszek.<tailnet>.ts.net`, shown under
**Machines** in the admin console after the first start, or `puszek-1...` if the name was
taken.

### 11.4 `config.yaml` and `.env`

```yaml
panel:
  enabled: true
  host: "0.0.0.0"            # reachable only inside the Compose network
  port: 8080
  public_url: "https://puszek.<tailnet>.ts.net"
  trusted_proxy: true
  client_ip_header: "X-Forwarded-For"
```

Tailscale Funnel replaces `X-Forwarded-For` with the visitor's address before it forwards a
request, so the rate limits count each visitor separately. Only the `tailscale` container
and the backup container share the network with the bot, and the backup container never
connects to it.

Add this line to `.env`, so every `docker compose` command (updates in section 8 too) includes
the `tailscale` service:

```sh
COMPOSE_PROFILES=panel
```

Without it, pass `--profile panel` to each command. Deployments without the panel do not set
it and run as before.

### 11.5 Start and check

```sh
docker compose pull
docker compose up -d
docker compose logs -f tailscale puszek
```

Wait for `Web panel listening on 0.0.0.0:8080` from the bot. Then open
`https://puszek.<tailnet>.ts.net` from a phone without Tailscale, so the request goes through
Funnel. Log in as a moderator. A member without a staff role gets the login page with "Only
moderators and the board can use the panel."

To check what the bot sees: `curl -sI https://puszek.<tailnet>.ts.net/api/health` answers
`200` with the security headers from the [panel page](modules/panel.md#protection).

### 11.6 Turning it off and removing the node

- **Pause:** `/module disable panel` on Discord. The panel answers 503 until it is enabled
  again.
- **Off:** set `panel.enabled: false`, remove `COMPOSE_PROFILES=panel` from `.env` and run
  `docker compose --profile panel down tailscale` and `docker compose up -d puszek`.
- **Remove the node** after a host break-in or when the panel is not needed any more. In the
  admin console, open **Machines**, the `puszek` node, **Remove**. Delete `tailscale/` on the
  host. A new start needs a new auth key.
