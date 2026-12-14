# Modules

Every module is on by default. Turn one off with `/module disable name` and on again with
`/module enable name`. The `admin` and `system` modules cannot be turned off. Many modules also
need a channel or a role before they do anything.

| Module | Name in `/module` | What it does | Needs |
| --- | --- | --- | --- |
| [Moderation](moderation.md) | `moderation` | Penalties, cases, notes, purge, locks | `channels.mod_log` |
| [Automod](automod.md) | `automod` | Removes spam, phishing, invites, dangerous files and secrets | `channels.mod_log` |
| [Anti-raid and anti-nuke](antiraid.md) | `antiraid` | Lockdown on join spikes, limits on destructive actions, structure backups | `channels.alerts` |
| [Logging](logging.md) | `logging` | Logs of messages, members and server changes | `channels.message_log`, `channels.member_log`, `channels.server_log` |
| [Onboarding](onboarding.md) | `onboarding` | Welcome message, rules, form, quarantine | `channels.welcome`, `channels.rules`, `roles.member`, `roles.newcomer` |
| [Role panels](roles.md) | `roles` | Roles that members pick themselves | A panel |
| [Tickets](tickets.md) | `tickets` | Private tickets and anonymous reports | `tickets.*` in `config.yaml` and a panel |
| [Events](events.md) | `events` | Events with sign-ups, reminders and attendance | `channels.events` |
| [Announcements and polls](announcements.md) | `announcements` | Announcements with a preview and schedule, polls | Nothing |
| [Suggestions](suggestions.md) | `suggestions` | Suggestions with votes and a status | `channels.suggestions` |
| [Starboard](starboard.md) | `starboard` | Copies of popular messages | `channels.starboard` |
| [Feeds](feeds.md) | `feeds` | Security news, KEV alerts, CVE lookups | `channels.news`, `channels.cve_alerts` |
| [Knowledge base](knowledge.md) | `knowledge` | Tags and lists of links | Nothing |
| [Admin and system](admin.md) | `admin`, `system` | Settings, modules and bot status | Nothing |

Set channels and roles with `/config set`, for example `/config set channels.news #news`. The
[configuration page](../configuration.md) lists every setting.
