# Puszek

Puszek is a Discord bot for a student cybersecurity club. It runs on the club's own machine and
serves one server. It replaces MEE6 and Carl-bot.

## Where to start

| You want to | Read |
| --- | --- |
| Use the bot as a member | [Member guide](member-guide.md), [po polsku](member-guide-pl.md) |
| Find a command | [Commands](commands.md) |
| Run the bot for the first time | [Getting started](getting-started.md) |
| Set up a module | [Modules](modules/index.md) |
| Change a setting | [Configuration](configuration.md) |
| Run the bot all the time, with backups | [Deployment](DEPLOYMENT.md) |
| Switch from MEE6 and Carl-bot | [Moving from MEE6 and Carl-bot](MIGRATION.md) |

## What it does

- **Moderation.** Warnings, timeouts, kicks and bans with numbered cases, plus channel locks and
  a server lockdown. See [Moderation](modules/moderation.md).
- **Protection.** Filters for spam, phishing links, invites and leaked tokens, and limits that
  stop raids and compromised staff accounts. See [Automod](modules/automod.md) and
  [Anti-raid and anti-nuke](modules/antiraid.md).
- **New members.** A welcome message, rules with an accept button, a form that gives roles and a
  quarantine for new accounts. See [Onboarding](modules/onboarding.md).
- **Club life.** Events with sign-ups and attendance, announcements, polls, suggestions and a
  starboard. See [Events](modules/events.md).
- **Contact with the board.** Private tickets and anonymous reports. See
  [Tickets](modules/tickets.md).
- **Security news.** RSS feeds, the CISA KEV catalog and CVE lookups. See
  [Feeds](modules/feeds.md).

## Staff levels

| Level | Who has it |
| --- | --- |
| everyone | Any member of the server |
| moderator | Members with a role from `roles.moderators`, and all admins |
| admin | Members with a role from `roles.board`, and the server owner |
| server owner | The owner of the Discord server |

The bot checks the level each time someone runs a command. Discord permissions such as
Administrator do not give a staff level.
