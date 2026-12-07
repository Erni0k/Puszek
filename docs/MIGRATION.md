# Migrating from MEE6 and Carl-bot

## Carl-bot reaction roles to Puszek role panels

Carl-bot hands out roles when members react to a message. Puszek uses role panels with
buttons or a select menu instead: no reactions to clean up, an ephemeral confirmation for
every change and they keep working after restarts. Each Carl-bot reaction role message
becomes one panel.

### 1. Write down what Carl-bot has

For every reaction role message (Carl-bot dashboard, section *Reaction Roles*), note:

- the channel and the message text,
- each emoji and the role it gives,
- the mode of the message, if it is not the normal one (for example *unique*).

### 2. Check the roles

Puszek refuses some roles that Carl-bot may have allowed:

- roles at or above the bot's highest role: move Puszek's role above them in
  *Server Settings -> Roles*;
- roles with Administrator, Manage Server, Manage Roles, Manage Channels, Ban Members,
  Kick Members, Manage Webhooks or other elevated permissions: such a role should never be
  self-assignable, so remove the permission or keep the role off the panel;
- staff roles (`roles.board`, `roles.moderators`), the member role and the newcomer role:
  these are handed out by staff or by onboarding only.

### 3. Recreate each message as a panel

| Carl-bot | Puszek |
| --- | --- |
| Reaction role message | `/roles panel create` + one `/roles panel add` per role |
| Message text / embed | `title` and `description` of the panel (without a description the panel lists its roles) |
| Emoji -> role | `/roles panel add panel role emoji:<emoji> label:<text>` |
| Normal mode (react to add, unreact to remove) | default: clicking toggles the role |
| *Unique* mode (one role at a time) | `exclusive:True` |
| Many roles on one message | `style:select` keeps it compact (up to 25 roles) |
| Other modes (verify, reversed, binding, temporary, limits) | not supported; use onboarding for the rules role |

Example: a Carl-bot message in `#roles` with 🔴 -> *CTF*, 🔵 -> *Web*, 🟢 -> *Forensics*:

```
/roles panel create name:interests title:Pick your interests style:buttons
/roles panel add panel:interests role:@CTF emoji:🔴
/roles panel add panel:interests role:@Web emoji:🔵
/roles panel add panel:interests role:@Forensics emoji:🟢
/roles panel post panel:interests channel:#roles
```

A *unique* message with year roles:

```
/roles panel create name:year title:Year of study style:select exclusive:True
/roles panel add panel:year role:@1st year
/roles panel add panel:year role:@2nd year
/roles panel post panel:year channel:#roles
```

Custom emojis must come from a server the bot is in; otherwise posting fails. Labels
default to the role name.

### 4. Switch over

1. Post all panels and test them with a non-staff account (`/roles panel list` shows
   where each one is).
2. Delete the Carl-bot reaction role messages, or turn off reaction roles in the Carl-bot
   dashboard, so members do not use both.
3. Members keep the roles they already have; nothing needs to be reassigned.

## MEE6 and Carl-bot welcome messages to Puszek onboarding

1. Turn off the welcome message in the MEE6 and Carl-bot dashboards.
2. Copy the text into `messages.welcome` (`/config set messages.welcome ...`). Replace the
   placeholders: MEE6 `{user}` and Carl-bot `{user.mention}` become `{member}`,
   `{user.name}`-style names become `{name}`, the server name becomes `{server}`.
3. Set `channels.welcome`, then the onboarding roles and rules as described in the
   README (*Onboarding*). If Carl-bot gave a role on joining or on a reaction under the
   rules, that is now the member role given by the button under `/rules post`.
