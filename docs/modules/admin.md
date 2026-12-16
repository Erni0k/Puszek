# Admin and system

These two modules are always on.

| Command | Level | What it does |
| --- | --- | --- |
| `/ping` | everyone | Check that the bot responds |
| `/status` | everyone | Show the version, uptime and latency |
| `/config view` | admin | Show every setting and mark the ones changed on Discord |
| `/config set key value` | admin | Change a setting without a restart |
| `/config reset key` | admin | Go back to the value in `config.yaml` |
| `/module list` | admin | Show which modules are on |
| `/module enable name`, `/module disable name` | admin | Turn a module on or off |

- **Disabled modules.** Their commands disappear from the command list on Discord and come back
  when you enable the module. If Discord does not accept the new command list, the reply says so.
  The change is saved anyway, and you can run the same command again to retry.
- **Checks.** The bot needs View Channel, Send Messages and Embed Links in a channel you set. It
  refuses roles with elevated permissions, staff roles and roles above its own or yours.
- **Log.** `channels.server_log` gets an entry for every changed setting.
- **Only in `config.yaml`.** Staff roles, cooldowns and the list of allowed HTTP domains cannot be
  changed on Discord. An admin account alone cannot give anyone a staff level through the bot.
- **Errors.** When a command fails unexpectedly, the person gets an error ID. The same ID is in
  `channels.bot_errors` and in the bot's log.
- **Uptime.** With `HEARTBEAT_URL` set, the bot pings that address every minute while it is
  connected. See [Uptime alerts](../DEPLOYMENT.md#6-uptime-alerts).

Every option with its limits is in the [command reference](../commands.md#admin).
