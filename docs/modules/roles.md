# Role panels

Self-assignable roles with buttons or a select menu (replaces Carl-bot reaction roles; see
[the migration guide](../MIGRATION.md)). All panel commands need the **admin** level.

| Command | What it does |
| --- | --- |
| `/roles panel create name title [description] [style] [exclusive]` | Create a panel; `style` is `buttons` or `select`; `exclusive` allows only one role of the panel at a time |
| `/roles panel add panel role [label] [emoji] [description]` | Add a role (at most 25 per panel) |
| `/roles panel remove panel role` | Remove a role |
| `/roles panel post panel [channel]` | Post the panel; posting again moves it and deletes the old message |
| `/roles panel list` | List panels and where they are posted |
| `/roles panel delete panel` | Delete a panel and its message |

Adding or removing a role updates a posted panel in place. Clicking a button toggles the
role; picking options in a select menu toggles each picked role. Replies are ephemeral and
clicks are limited by `cooldowns.button_*` plus `cooldowns.role_toggle_rate` per
`cooldowns.role_toggle_per_seconds` (3 per 10 s by default).

Only roles below the bot's (and your own) highest role can be added. Roles with
Administrator, Manage Server, Manage Roles, Manage Channels, Ban Members, Kick Members,
Manage Webhooks or other elevated permissions, managed roles, staff roles
(`roles.board`, `roles.moderators`), the member role and the newcomer role are refused.
These checks run again on every click, and the panel, its message and the role in each
button or option are verified against the database, so a modified client cannot get a
role the panel does not offer. Panels keep working after restarts.

Every option with its limits is in the [command reference](../commands.md#roles).
