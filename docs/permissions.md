# Permissions

The invite link asks for the permissions below. The bot never needs Administrator. This list is
generated from [bot/core/required_permissions.py](../bot/core/required_permissions.py).

<!-- generated: permissions -->

- `automod.native` is the sync with Discord's AutoMod rules. It is off by default, and the invite
  link has Manage Server only with `--native-automod`.
- `bootstrap` is the script that creates log channels and roles.
- `/lock` and `/lockdown` can only deny permissions the bot has. That is why moderation needs Add
  Reactions and the thread permissions.

To leave out permissions of modules you will not use:

```sh
uv run python -m bot.tools.invite APPLICATION_ID --guild-id SERVER_ID --exclude events tickets
```

## Role order

The bot can only give, remove or moderate roles below its own. Put the **Puszek** role above the
member, newcomer and panel roles, and below the board's roles. Anti-nuke can only remove staff
roles that are below Puszek.

## Intents

Turn on **Server Members Intent** and **Message Content Intent** in the Developer Portal. The bot
does not use the Presence Intent.
