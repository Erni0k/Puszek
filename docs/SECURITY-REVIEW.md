# Security review

Review of the whole repository before permanent deployment, done on 2026-12-14 on the branch
`chore/security-review`. It assumes that club members will try to break the bot, that one
moderator account may be compromised, and that the server owner is trusted.

The review was done by reading the code and running the tools below, with short scripts to
confirm some of the findings. Nobody has attacked a running bot yet. The checklist at the end
is for that.

Tickets, suggestions, tags and the starboard were removed on 2026-12-16. Findings M7, M8 and L1
stay here as history.

The web panel and its deployment through Tailscale Funnel were reviewed on 2026-12-20 on the
branch `feat/panel-deploy`. See [Web panel review](#web-panel-review).

## Summary

| Severity | Found | Fixed |
| --- | --- | --- |
| High | 2 | 2 |
| Medium | 8 | 8 |
| Low | 13 | 13 |

High means a member or moderator gets rights they should not have, or removes a protection.
Medium means a protection can be bypassed, private content leaks, or one person can disturb
the server. Low means noise, hardening or a minor leak.

## Findings

Every finding below is fixed. The last column is the title of the commit with the fix and its
tests.

### High

| # | Finding | Commit |
| --- | --- | --- |
| H1 | `/config set roles.member` accepted a board or moderator role that has no Discord permissions of its own. Staff levels come from role IDs, so everyone who accepted the rules would have become staff. `/config set` and onboarding now refuse staff roles. Roles with Mute, Deafen, Move Members or View Server Insights count as elevated too. | Refuse staff roles as member or newcomer role |
| H2 | Anti-nuke did not count bans and kicks made with the bot's commands, because the audit log shows the trusted bot as the actor. A compromised moderator could empty the server with `/ban`. The moderation module now reports the real actor. An automatic kick or ban after `/warn` counts for the person who gave the warning. | Count staff kicks and bans made through the bot in anti-nuke |

### Medium

| # | Finding | Commit |
| --- | --- | --- |
| M1 | A moderator could delete the audit trail with `/purge` in a log channel, even without Manage Messages there. | Refuse /purge in log channels |
| M2 | `/case edit`, `/note`, `/unban` and `/onboarding release` did not check the role hierarchy. A moderator could rewrite the reason of a case about themselves. | Check role hierarchy for notes, unbans, case edits and releases |
| M3 | One person who left and rejoined 10 times in a minute triggered a server lockdown. The detector now counts accounts. | Count accounts instead of joins in raid detection |
| M4 | The phishing filter missed `[text](https://host)`, `**https://host**`, backslashes, percent-encoded hosts and subdomains with underscores. Encoded invites passed too. | Detect disguised phishing links and invites |
| M5 | Automod did not check edits of messages that had left the cache, forwarded messages or polls. A member could edit a phishing link into an old message. | Check uncached edits, forwards and polls in automod |
| M6 | Invites, dangerous attachments and secrets were only deleted, so a member could repeat them without limit. More than 5 deletions in 10 minutes now end in a timeout. | Time out members who keep breaking delete-only automod rules |
| M7 | Edited and deleted ticket messages were copied to `message_log`, and automod quoted them in `mod_log`. Moderators can read both, but only the board may read tickets. | Keep ticket content out of the logs |
| M8 | One person could open and close tickets in a loop and add the board to a new thread each time. `tickets.open_limit` now allows 5 per 24 hours. | Limit how many tickets one person can open |

### Low

| # | Finding | Commit |
| --- | --- | --- |
| L1 | `/suggest` let the bot post phishing links, invites and secrets for a member. Automod skips the bot's own messages. | Check suggestions with automod before posting |
| L2 | `/event list` had no staff check, although the README lists it as a moderator command. | Require the moderator level for /event list |
| L3 | Staff could point `/lock`, `/unlock`, `/slowmode` and `/event create` at channels they cannot see or write in. | Require channel access for lock, slowmode and event posts |
| L4 | Database errors quoted the values of the failed row in the process log. At `LOG_LEVEL=DEBUG` every SQL value was logged. A message that mentioned the bot was logged as an unknown command with its text. | Keep message text and SQL values out of the process log |
| L5 | The HTTP client sent custom headers, such as the NVD API key, to the next host after a redirect. Only hosts on the allowlist could receive them. | Drop custom headers on redirects to another host |
| L6 | Autocomplete had no rate limit and no staff check. Forms had no rate limit. An error that a member can repeat could flood `bot_errors`. | Limit autocomplete, forms and error posts |
| L7 | Each vote, sign-up and star queued its own message edit, so a burst of clicks delayed the bot. A vote in the last second could replace the results of a closed poll. | Merge bursts of message refreshes into one |
| L8 | Two clicks at the same moment caused a database error and an error report. | Answer double clicks instead of reporting an error |
| L9 | A hostile feed could block the bot for seconds: cleaning 100,000 `<` characters took 4 seconds. | Parse feeds in a thread and in linear time |
| L10 | 14 uses of `/backup create` deleted all daily backups. | Rate limit manual backups |
| L11 | Event and announcement lists escaped `@` but not `<#channel>` mentions. Nothing could ping. | Use one escaping helper for events and polls |
| L12 | Event autocomplete failed on numbers too long for the database and on characters such as `²`. | Require channel access for lock, slowmode and event posts |
| L13 | The bot image contained pip and setuid programs. The containers had no process limit, the bot had no memory limit, and `/tmp` allowed running programs. | Harden the containers |

## Result per area

| Area | Result |
| --- | --- |
| Command checks | Every command outside a fixed public list has a `require_staff` check. `tests/test_security.py` fails when a new command has none. The moderation service calls `ensure_can_act_on` for every action on a person. |
| Privilege escalation | `/config` cannot change staff roles, cooldowns or HTTP settings. Role panels refuse staff, elevated, managed and onboarding roles when a role is added and on every click. |
| Pings | The default `AllowedMentions` blocks `@everyone`, `@here` and roles. No code turns `everyone` on. Only board alerts and the role an admin picks in `/announce` can ping a role. User text is escaped before it goes into an embed or a card. Mentions in cards can ping, unlike in embeds, so `send_card` turns all mentions off. |
| Persistent views | A `custom_id` is only a hint. Panels, polls and events are looked up in the database and compared with the message and the server. Rights are checked on every click. |
| SQL | All queries use the ORM with bound parameters. The only raw SQL is a constant in an index definition. |
| SSRF | Only `bot/core/http.py` creates an HTTP session. It allows HTTPS to hosts on the allowlist and checks each redirect. The bot never requests a URL from a member. It resolves invite codes through the Discord API. |
| Secrets | gitleaks found nothing in the history of all branches. Known secrets are redacted in logs and error reports. |
| Limits | All commands, buttons, forms and autocomplete have limits per user. All text options have a maximum length. |
| Dependencies | pip-audit and bandit report nothing. |
| Docker | Both containers run as user 10001 with a read-only filesystem, no capabilities and `no-new-privileges`. |

## Tools

| Tool | Scope | Result |
| --- | --- | --- |
| gitleaks | full history of all branches | no leaks |
| pip-audit | runtime and development dependencies | no known vulnerabilities |
| bandit | `bot/` | no issues |
| pytest, ruff | whole repository | pass |
| Docker | both images on amd64, run without a network and with the limits from `docker-compose.yml` | migrations, the bot's start up to the Discord login, and an encrypted backup work |

## Accepted risks

These were left as they are. Check them again when the setup changes.

| Risk | Why it is accepted, or what to do |
| --- | --- |
| Ten accounts that join within a minute lock the server. | This is the purpose of the feature. `/unlockdown` restores the permissions. Set `antiraid.auto_lockdown: false` to get only an alert. |
| Anti-nuke acts after the limit, so a few bans or deletions always go through. | Restore channels and roles with `/backup restore`. Only `/unban` lifts bans. |
| An admin can redirect log channels and disable modules. | Admins are trusted. `/config` changes are posted to `server_log`. Give `roles.board` to as few people as possible. |
| Roles that only open channels can be put on role panels. | The bot cannot know which channels are sensitive. Check the role's channels before `/roles panel add`. |
| New accounts are not quarantined when `roles.newcomer` is not set. | Set the role before launch. |
| `message_log` copies messages from every channel the bot can see. | Add board channels to `logging.ignored_channels`. |
| The bot can see the board's channels, so they are in the structure backups. | Their messages are kept out of the logs with `logging.ignored_channels`, but whoever takes over the bot token can read them. Rotate the token at once if it leaks (see [DEPLOYMENT.md](DEPLOYMENT.md#9-token-leak-rotating-the-token)). Without View Channel the backup skips these channels and a restore cannot bring them back. |
| Moderators can read cases and notes about themselves. | They cannot change them. |
| Ticket threads, channels and transcript files from before the removal stay on Discord without the protection that tickets had. | Delete them by hand, see [DEPLOYMENT.md](DEPLOYMENT.md#updating-from-a-version-with-tickets). Older backups keep transcripts for up to `BACKUP_KEEP_DAYS` (30) days. |
| Deletions of uncached messages are not logged. | Discord does not send their content. |
| GitHub Actions are pinned to tags and base images have no digests. | Pin them to commit hashes and digests if the repository gets more maintainers. |
| Published images get system updates only when a new image is built. | Rebuild at least once a month. |
| With the web panel on, anyone on the internet can reach it through Tailscale Funnel. | Only a Discord login opens the API, and the staff level comes from `roles.board` and `roles.moderators` on every request. Losing the role ends all sessions. Funnel is allowed only for the tagged panel node. Keep `panel.enabled: false` and the `panel` profile off when nobody uses the panel. |
| With `panel.trusted_proxy: true` the bot believes `X-Forwarded-For`. | Funnel replaces the header with the visitor's address. Inside Docker only the `tailscale` and `backup` containers can reach the port. Without Docker, keep it off if other users have accounts on the host. |
| Someone with many addresses (or many /64 blocks) can fill the 1000 pending logins, and new logins fail for up to 10 minutes. | Open sessions and the Discord commands keep working. Disable the panel with `/module disable panel` during an attack. |
| A stolen session cookie works for up to `panel.session_hours` (8). There is no idle timeout. | The cookie is HttpOnly, Secure and `__Host-`. Remove the person's staff role or run `python -m bot.tools.panel_sessions --revoke-all`. |
| `tailscale/` on the host holds the panel node's key. | Whoever has it can run the node and receive the panel's traffic. Keep it at mode 700, owned by root. After a break-in, remove the node in the Tailscale admin console ([DEPLOYMENT.md](DEPLOYMENT.md#116-turning-it-off-and-removing-the-node)). |

## Web panel review

Scope: `bot/cogs/panel/`, `panel/`, the `tailscale` service in `docker-compose.yml`,
`deploy/tailscale/serve.json` and `bot/tools/panel_sessions.py`. The review assumes that the
panel is public on the internet, that a moderator account may be compromised and that members
will rename themselves, channels and roles to attack it.

It was done by reading the code, with tests (aiohttp test client, vitest with jsdom) for each
finding, `docker compose config` for the Compose file and Tailscale's source code for the
headers Funnel sends. Nobody has attacked a running panel yet: the checklist below is for that.

### Findings

All are fixed in the commit "Add panel deployment and security review", with tests.

| # | Severity | Finding |
| --- | --- | --- |
| P1 | Low | `/auth/login` and `/auth/callback` showed failures to the browser as raw JSON. They now send it to `/login?error=<code>`. The login page shows a fixed text for each known code and ignores anything else, so a link cannot put text on the page. |
| P2 | Low | A missing file such as an old `/assets/*.js` got `index.html` with status 200. After an update the browser kept the old page and failed quietly. Missing files now answer 404, and `index.html` is sent with `Cache-Control: no-cache`. |
| P3 | Low | Failed logins (a used state, no staff level) left no trace. Each one now logs `Panel login failed: <code>`, without user ID, address, code or token. Refusals by the rate limit are not logged, so a flood from the internet cannot fill the log. |
| P4 | Low | Expired sessions stayed in the database until the next login. The cog deletes them every hour, and `python -m bot.tools.panel_sessions --revoke-all` ends every session after a leak. |
| P5 | Low | When the `panel_audit` entry could not be written after a change, the client got 500 although the change was saved. A retry could post an announcement twice. The error is now reported to `channels.bot_errors`, the `mod_log` post says the entry is missing, and the client gets the normal answer. |
| P6 | Low | The login limit counted each IPv6 address on its own. A client with a /64 block could send unlimited attempts and fill the pending logins. IPv6 now counts per /64. |
| P7 | Low | Requests with made-up session cookies had no limit before the database lookup. `/api` now allows 300 requests per minute per address. |
| P8 | Low | The header Funnel sends was not known, so `panel.trusted_proxy` stayed off and all visitors shared one login limit. Funnel sets `X-Forwarded-For` to the visitor's address and replaces any value the visitor sent (`addProxyForwardedHeaders` in `ipn/ipnlocal/serve.go`). The deployment turns `trusted_proxy` on. |

Also changed, without a security effect: the HTTP status of expected errors is set in one
place, `error_middleware` in `bot/cogs/panel/server.py`. A stale setting answers 409, a
refusal by the rules about who may act on whom (`NotAllowedError`) answers 403, any other
`UserFacingError` answers 400. The routes no longer convert errors themselves, and the status
codes are the same as before.

### Result per area

| Area | Result |
| --- | --- |
| Login | OAuth2 code flow with PKCE (S256) and the `identify` scope only. The `state` works once, expires after 10 minutes and is bound to a cookie in the browser that started the login. The Discord token is used once and dropped. |
| Access | Every `/api` route except `/api/health` needs a session and checks the staff level from the roles on each request. A test calls every route without a session. Levels for events and announcements come from the commands' own checks. |
| Sessions | Only SHA-256 hashes are stored. The `__Host-` cookie is HttpOnly, Secure and SameSite=Lax. Sessions last 8 hours, at most 5 per person. A login replaces the browser's old session, and losing the staff role ends them all. |
| CSRF | Changes need the CSRF token of the same session, the panel's `Origin` and a JSON body. |
| XSS | React renders Discord data as text. ESLint refuses `dangerouslySetInnerHTML`, `innerHTML` and `document.write`. Links go only to `https://discord.com/` and avatars only to the Discord CDN. The CSP has no `unsafe-inline` and no outside scripts. |
| IDs in requests | Cases, events, announcements and logs are filtered by the home server. Channel and role IDs are looked up on the home server. Setting keys and module names come from fixed lists. Logs show only channels the person can read on Discord. |
| Input | Request bodies and parameters are checked by pydantic models that refuse unknown fields, with length limits. Bodies are capped at 64 KB. Errors name the field, never the value. |
| Limits | 10 logins and 10 callbacks per minute per address (IPv6 per /64), 300 API requests per minute per address and 60 per session. |
| Headers | CSP, HSTS, `nosniff`, `Referrer-Policy: no-referrer`, `frame-ancestors 'none'` and `no-store` on `/api` and `/auth`. No CORS headers, so other sites cannot read answers. |
| Logs | No access log. Failed logins are logged by code, except refusals by the rate limit. Unexpected errors carry an ID, with the traceback only in the bot's log. |
| Deployment | The bot publishes no port on the host. Tailscale runs in userspace mode without `NET_ADMIN` or `/dev/net/tun`, with no capabilities and `no-new-privileges`, in a Compose profile that is off by default. The ACL allows Funnel for the panel's tag only. `tailscale.env` and `tailscale/` are kept out of git and of the image. |
| Dependencies | `npm audit` reports nothing for the panel. |

### Checklist results

The checklist below was run as far as it can be without a test server and a running Tailscale
node. "Test" names the test that covers the point.

| Point | Result | How it was checked |
| --- | --- | --- |
| Member login | pass | `test_non_staff_cannot_log_in`, `test_login_redirects_to_discord_with_pkce` (scope `identify`), `test_refused_login_is_logged_without_the_account`. The Discord consent page was not opened. |
| Repeated state | pass | `test_state_works_only_once`, `test_state_is_bound_to_the_browser`, `test_state_expires_after_ten_minutes`, `test_cancelled_login_uses_up_the_state`, `test_unknown_state_is_refused_without_calling_discord`. |
| Error text in the login address | pass | `test_failed_login_goes_to_the_login_page_with_a_fixed_code`, `LoginPage.test.tsx`, "ignores an error text in the login address" in `App.test.tsx`. |
| CSRF | pass | `test_changes_need_csrf_origin_and_json`, `test_csrf_token_of_another_session`, `test_edit_reason_needs_csrf`, `test_create_event_needs_the_csrf_token`. |
| XSS through a nickname, channel and role named `<img src=x onerror=alert(1)>` | pass | `xss.test.tsx` (nickname in the header, channel and role in the settings lists), `App.test.tsx`, `SettingsPage.test.tsx`, `LogsPage.test.tsx`, `CasesPage.test.tsx`, ESLint rules. Checked in jsdom, not in a real browser. |
| Changed IDs | pass | `test_cases_of_another_server_are_hidden`, `test_events_of_another_server_are_refused`, `test_get_case`, `test_unknown_event`, `test_protected_and_unknown_modules`, `test_invalid_values_are_refused`, `test_logs_show_only_channels_the_person_can_see`, `test_member_who_cannot_post_in_the_channel_is_refused`. Announcements of another server: by reading `AnnouncementService.cancel`, which filters by the home server. |
| Admin routes as moderator | pass | `test_moderator_cannot_change`, `test_moderators_cannot_use_announcements_or_attendance`, `test_admin_level`. |
| Session after losing the role | pass | `test_removed_role_ends_every_session`, `test_member_who_left_loses_access`, `test_admin_level`. |
| Limits | pass | `test_login_rate_limit_per_address`, `test_login_rate_limit_behind_a_trusted_proxy`, `test_ipv6_clients_share_a_limit_per_64`, `test_api_rate_limit_per_address`, `test_api_rate_limit_per_session`, `test_body_over_64_kb_is_refused`. |
| Headers and CSP | pass | `test_security_headers`, `test_static_files` (also the 404 for a missing asset). Headers after Funnel were not checked. |
| Secrets in the log | pass | `test_secrets_and_tokens_stay_out_of_the_logs` runs the server the cog starts, with a login, a logout and a refused login. |
| Panel off | pass | `test_disabled_panel_opens_no_port`. `docker compose config` without the profile gives the same services as before (`puszek`, `backup`). |
| Funnel and ACL | not run | Needs a tailnet. `X-Forwarded-For` was checked in Tailscale's source code, not on a running node. |

## Internal pentest checklist

Test on a separate server with a separate bot token, never on the club server. Attack only
the bot and that server. Do not flood Discord's API, and do not use real passwords or tokens.

You need four accounts: the owner, an admin (`roles.board`), a moderator
(`roles.moderators`) and a member without roles. Set every channel from
`config.example.yaml`. Write down the time, the account and the result of each test. Report a
failed test as described in [SECURITY.md](../SECURITY.md), not in a public issue.

### Staff commands

- [ ] As admin, show a staff command to members under Server Settings, Integrations. As
      member, run it. The bot refuses, and autocomplete shows nothing.
- [ ] As moderator, try `/config set`, `/module disable`, `/announce` and `/backup create`.
- [ ] As moderator, warn, time out, kick and ban yourself, the bot, the owner, another
      moderator and an admin. Each attempt fails and creates no case.
- [ ] Ask the owner to warn the moderator. As moderator, change that case with `/case edit`.
- [ ] As moderator, run `/purge` in each log channel.
- [ ] As moderator, use `/lock` and `/slowmode` with the ID of a channel you cannot see.
- [ ] Remove the moderator role while that person has a form or preview open. Submitting it
      fails.

### Privilege escalation

- [ ] As admin, set `roles.member` and `roles.newcomer` to a staff role, a role with Kick
      Members and a role above your own.
- [ ] As admin, add the same roles and the member role to a role panel.
- [ ] Post a panel, then give one of its roles Manage Messages. Clicking the button no longer
      grants the role.
- [ ] With a short script and the test bot's token, post a copy of a panel, poll or event
      button that has a changed ID in its `custom_id`. As member, click it. The bot
      refuses. Do not use modified clients or scripts on user accounts, because Discord bans
      them.
- [ ] As a new account, leave and rejoin during quarantine. You stay quarantined.

### Pings

Use this text: `@everyone @here <@&ROLE_ID> <@USER_ID> <#CHANNEL_ID> [x](https://example.com)`.

- [ ] Use it as a nickname, then join, get a warning and sign up for an event.
- [ ] As moderator, use it in `/poll create`, `/event create` and a warning reason.
- [ ] As admin, use it in `/announce` with and without a role. Only the chosen role is pinged.
- [ ] Edit and delete a message with this text. The log entry pings nobody.

### Automod

Add a harmless test domain to `automod.blocked_domains`.

- [ ] Post the domain as `[x](https://domain)`, `**https://domain**`, `https://domain\@good.example`,
      `https://sub_domain.domain`, with `%2e` for the dot, and in capitals.
- [ ] Post a normal message, wait until the bot has restarted, then edit the domain into it.
- [ ] Forward a message with the domain from another server. Put it in a poll.
- [ ] Send an invite to another server as plain text and percent-encoded.
- [ ] Post six blocked attachments in 10 minutes. The sixth one gives a timeout.
- [ ] Post a fake token in the format of a GitHub token. It is deleted and does not appear in
      any log channel, in the database or in `docker compose logs`.
- [ ] Find a new way to post the domain as a clickable link. Report every one that works.

### Flooding

- [ ] Click a poll, a role button and an event button as fast as possible with several
      accounts. `/ping` still answers, and the numbers are right when you stop.
- [ ] Vote from two devices at the same moment. Only one vote counts.
- [ ] Vote in the last second of a poll. The results stay visible.
- [ ] Run one command in a loop. You get the cooldown message.
- [ ] Type fast in an option with autocomplete for a minute.
- [ ] Use the maximum length in every text field, with emoji, zero-width characters and
      right-to-left text.

### Raid and nuke

- [ ] Leave and rejoin 10 times in a minute with one account. No lockdown starts.
- [ ] Lower `thresholds.raid_join_count` to 3 and join with 3 accounts. The lockdown starts,
      and `/unlockdown` restores every permission.
- [ ] As moderator, ban 6 test accounts with `/ban` within a minute. You lose your roles, and
      the board gets an alert.
- [ ] Repeat with `/kick`, and with bans made in the Discord client.
- [ ] Delete a channel and a role. `/backup restore` works for the owner and is refused for an
      admin.

### Server and deployment

- [ ] Search `docker compose logs` for the bot token and message texts.
- [ ] In the container, `id` shows 10001, `touch /app/x` fails and `pip` does not exist.
- [ ] `.env` and `backup.env` have mode 600, and `data/` has mode 700.
- [ ] The Puszek role has no Administrator permission.
- [ ] Invite the test bot to a second server. It leaves at once.
- [ ] Restore a backup by following [DEPLOYMENT.md](DEPLOYMENT.md).

### Web panel

Use the test bot's panel behind Funnel, opened from a device that is not in the tailnet.
Rename a test member, a channel and a role to `<img src=x onerror=alert(1)>` first.

- [ ] As member, log in to the panel. Discord asks only for `identify`, and the login page says
      "Only moderators and the board can use the panel."
- [ ] Open the callback URL a second time, in another browser and after 10 minutes. Each one
      ends on the login page with an error, and no session cookie is set.
- [ ] Change `error=` in the login page address to any text. The page shows nothing from it.
- [ ] Send `POST /auth/logout` and a settings change without `X-CSRF-Token`, with the token of
      another session, with another `Origin` and as form data. All are refused and nothing
      changes.
- [ ] Open the Status, Settings, Cases and Events pages with the renamed member, channel and
      role. The names show as text, no image loads and no alert opens.
- [ ] Change the IDs in requests: a case, event or announcement number from another server or
      that does not exist, a channel or role ID from another server, an unknown setting key
      or module. Each is refused.
- [ ] As moderator, call admin routes (`PUT /api/settings/...`, `/api/announcements`). The bot
      answers 403.
- [ ] As moderator, log in, then remove the moderator role. The next request answers 403, and
      all of that person's sessions are gone. As admin, lose the board role: the session
      keeps only the moderator level.
- [ ] Send 11 logins in a minute, 61 API requests in a minute with one session, and 301 with
      made-up cookies. Each limit answers 429 or the login page with the rate limit text.
- [ ] Send a body larger than 64 KB. The bot answers 413.
- [ ] Check the headers of `/`, `/api/me` and `/auth/login`: `Content-Security-Policy` without
      `unsafe-inline`, HSTS, `nosniff`, `Referrer-Policy: no-referrer`, and `no-store` on
      `/api` and `/auth`. Open a missing `/assets/x.js`: 404.
- [ ] Search the bot's log for the client secret, `code=`, the session cookie and member IDs
      from failed logins.
- [ ] With `panel.enabled: false`, nothing answers on `panel.port`. Without the `panel`
      profile, `docker compose ps` shows no `tailscale` container.
- [ ] In the Tailscale admin console, only the panel node has the `funnel` attribute, and it
      cannot reach other devices in the tailnet.
