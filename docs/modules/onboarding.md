# Onboarding

Replaces the MEE6 and Carl-bot welcome messages. There is no email verification.

1. **Roles.** Create a member role (e.g. *Członek*) and a newcomer role (e.g. *Nowy*) below
   the bot's role, without elevated permissions. Give `@everyone` only the rules channel,
   give the member role the normal channels and give the newcomer role a reduced set (for
   example a read-only welcome channel). Set them with `/config set roles.member @Członek`
   and `/config set roles.newcomer @Nowy` (or under `roles` in `config.yaml`).
2. **Channels.** `channels.welcome` gets the welcome message; `channels.rules` is where
   `/rules post` posts by default and what `{rules}` links to.
3. **Welcome message.** `messages.welcome` (also `/config set messages.welcome ...`) with
   the placeholders `{member}` (mention), `{name}` (display name), `{server}` and
   `{rules}`. Only the new member is pinged, whatever the template contains.
4. **Rules.** Set `onboarding.rules_title`, `onboarding.rules_text` and
   `onboarding.accept_label` in `config.yaml`, then run `/rules post [channel]` (admin).
   The button keeps working after restarts; posting again adds a new message.
5. **Form (optional).** `onboarding.survey` holds up to 5 questions (e.g. field of study,
   year, experience level); each is a select menu whose options map to roles. After
   accepting the rules the member gets the form; the chosen option's role is given and the
   other options' roles of that question are removed. Clicking the button again reopens
   the form. Leave the list empty to skip it. See the example in
   [config.example.yaml](../../config.example.yaml).
6. **Quarantine.** Accounts younger than `onboarding.quarantine_days` (default 7; `0` turns
   it off; also `/config set onboarding.quarantine_days`) get the newcomer role when they
   join and a "New account quarantined" entry in `channels.member_log`. If they accept the
   rules, they get the member role automatically once the account is old enough (a task
   checks every 5 minutes). Moderators can end it early with `/onboarding release member`.

| Command | Level | What it does |
| --- | --- | --- |
| `/rules post [channel]` | admin | Post the rules with the accept button |
| `/onboarding release member` | moderator | End a member's quarantine now |

Roles handed out by onboarding are checked on every use: the bot refuses roles with
elevated permissions, managed roles and roles at or above its own, and never hands out
staff roles through the form.

Every option with its limits is in the [command reference](../commands.md#onboarding).
