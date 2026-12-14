# Security review

Review of the whole repository before permanent deployment, done on 2026-12-14 on the branch
`chore/security-review`. It assumes that club members will try to break the bot, that one
moderator account may be compromised, and that the server owner is trusted.

The review was done by reading the code and running the tools below, with short scripts to
confirm some of the findings. Nobody has attacked a running bot yet. The checklist at the end
is for that.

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
| Privilege escalation | `/config` cannot change staff roles, cooldowns or HTTP settings. Role panels refuse staff, elevated, managed and onboarding roles when a role is added and on every click. Tickets give access to the author and the board only. |
| Pings | The default `AllowedMentions` blocks `@everyone`, `@here` and roles. No code turns `everyone` on. Only board alerts and the role an admin picks in `/announce` can ping a role. User text is escaped before it goes into an embed. |
| Persistent views | A `custom_id` is only a hint. Panels, polls, events and suggestions are looked up in the database and compared with the message and the server. Tickets are looked up by channel. Rights are checked on every click. |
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
| `message_log` copies messages from every channel the bot can see, except tickets. | Add board channels to `logging.ignored_channels`. |
| Moderators can read cases and notes about themselves. | They cannot change them. |
| Transcript files in `tickets.archive_channel` and archived ticket threads stay on Discord. The bot deletes transcripts only from its database, after `tickets.transcript_retention_days` (365). | The board deletes old files and threads by hand. Backups keep a deleted transcript for up to `BACKUP_KEEP_DAYS` (30) more days. |
| Deletions of uncached messages are not logged. | Discord does not send their content. |
| GitHub Actions are pinned to tags and base images have no digests. | Pin them to commit hashes and digests if the repository gets more maintainers. |
| Published images get system updates only when a new image is built. | Rebuild at least once a month. |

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
- [ ] As moderator, run `/purge` in each log channel and in the ticket archive.
- [ ] As moderator, use `/lock` and `/slowmode` with the ID of a channel you cannot see.
- [ ] Remove the moderator role while that person has a form or preview open. Submitting it
      fails.

### Privilege escalation

- [ ] As admin, set `roles.member` and `roles.newcomer` to a staff role, a role with Kick
      Members and a role above your own.
- [ ] As admin, add the same roles and the member role to a role panel.
- [ ] Post a panel, then give one of its roles Manage Messages. Clicking the button no longer
      grants the role.
- [ ] With a short script and the test bot's token, post a copy of a panel, poll, event or
      suggestion button that has a changed ID in its `custom_id`. As member, click it. The bot
      refuses. Do not use modified clients or scripts on user accounts, because Discord bans
      them.
- [ ] As a new account, leave and rejoin during quarantine. You stay quarantined.

### Pings

Use this text: `@everyone @here <@&ROLE_ID> <@USER_ID> <#CHANNEL_ID> [x](https://example.com)`.

- [ ] Use it as a nickname, then join, get a warning, sign up for an event and open a ticket.
- [ ] Send it in `/suggest`, a ticket, an anonymous report and a ticket close reason.
- [ ] As moderator, use it in `/tags add`, `/poll create`, `/event create` and a warning reason.
- [ ] As admin, use it in `/announce` with and without a role. Only the chosen role is pinged.
- [ ] Edit and delete a message with this text. The log entry pings nobody.

### Automod

Add a harmless test domain to `automod.blocked_domains`.

- [ ] Post the domain as `[x](https://domain)`, `**https://domain**`, `https://domain\@good.example`,
      `https://sub_domain.domain`, with `%2e` for the dot, and in capitals.
- [ ] Post a normal message, wait until the bot has restarted, then edit the domain into it.
- [ ] Forward a message with the domain from another server. Put it in a poll.
- [ ] Send an invite to another server as plain text, percent-encoded and through `/suggest`.
- [ ] Post six blocked attachments in 10 minutes. The sixth one gives a timeout.
- [ ] Post a fake token in the format of a GitHub token. It is deleted and does not appear in
      any log channel, in the database or in `docker compose logs`.
- [ ] Find a new way to post the domain as a clickable link. Report every one that works.

### Tickets and privacy

- [ ] As member and as moderator, look for another person's ticket in the channel and thread
      list, the search and the log channels.
- [ ] Edit and delete messages in your ticket. Nothing appears in `message_log`.
- [ ] Open and close tickets in a loop. The sixth one within 24 hours is refused.
- [ ] Press **Claim** as the author, and **Close** as someone who was added to the thread.
- [ ] Send an anonymous report, then look for the author in the channel, the logs and the
      database.
- [ ] Star a message in a ticket and in a private channel. No copy appears on the starboard.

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

- [ ] Search `docker compose logs` for the bot token, the ticket salt and message texts.
- [ ] In the container, `id` shows 10001, `touch /app/x` fails and `pip` does not exist.
- [ ] `.env` and `backup.env` have mode 600, and `data/` has mode 700.
- [ ] The Puszek role has no Administrator permission, and only the members who need it have
      Manage Threads.
- [ ] Invite the test bot to a second server. It leaves at once.
- [ ] Restore a backup by following [DEPLOYMENT.md](DEPLOYMENT.md).
