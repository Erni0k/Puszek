# Getting started

This page gets the bot running on your own computer with a test server. To run it all the time,
follow [Deployment](DEPLOYMENT.md) afterwards.

You need [git](https://git-scm.com), [uv](https://docs.astral.sh/uv/) and a Discord server you
own. The commands work in PowerShell, bash and zsh.

## 1. Create the Discord application

1. Open the [Developer Portal](https://discord.com/developers/applications) and click **New
   Application**.
2. In **Installation**, set *Install Link* to **None**.
3. In **Bot**, turn **Public Bot** off. Turn **Server Members Intent** and **Message Content
   Intent** on, then click **Save Changes**. The bot cannot connect without these two intents.
4. In **General Information**, copy the **Application ID**.
5. In **Bot**, click **Reset Token** and copy the token. You will paste it into `.env` in step 2.

!!! danger "The token is the bot's password"
    Keep it only in `.env`. If it leaks, reset it in the Developer Portal right away.

## 2. Download and configure the bot

```sh
git clone https://github.com/Erni0k/Puszek.git
cd Puszek
uv sync
cp .env.example .env
cp config.example.yaml config.yaml
```

Open `.env` and fill in two values:

- `DISCORD_TOKEN`: the token from step 1;
- `GUILD_ID`: the ID of your server. Turn on Developer Mode in Discord (*User Settings,
  Advanced*), right-click the server icon and choose *Copy Server ID*.

The bot leaves every server other than `GUILD_ID`.

## 3. Invite the bot

```sh
uv run python -m bot.tools.invite APPLICATION_ID --guild-id SERVER_ID
```

Open the link it prints and confirm. The link asks for the permissions on the
[permissions page](permissions.md) and never for Administrator.

In *Server Settings, Roles*, put the **Puszek** role above the roles it hands out and above the
roles of the members it moderates. Keep it below the board's roles.

## 4. Create log channels and roles

```sh
uv run python -m bot.tools.bootstrap
```

This only shows what is missing. Add `--apply` to create it. The script then prints channel and
role IDs. Copy them into the `channels:` and `roles:` sections of `config.yaml`.

## 5. Start the bot

```sh
uv run alembic upgrade heads
uv run python -m bot.main
```

The bot is online when the log says `Ready as Puszek#...`. Stop it with Ctrl+C. Run only one copy
with the same token, because two copies would both react to everything.

Run `/ping` and `/status` on the server. If Discord does not show the commands, press Ctrl+R.

## 6. First settings

1. Give yourself the *Board* role and your moderators the *Moderators* role.
2. Run `/config set channels.welcome #channel` and `/config set channels.rules #channel`.
3. Write your rules in `onboarding.rules_text` in `config.yaml`, restart the bot and run
   `/rules post`.
4. Give the *Member* and *Newcomer* roles access to the right channels. The script creates them
   without permissions.
5. Turn on more modules. The [module list](modules/index.md) shows what each one needs.

## Problems

| What you see | What to do |
| --- | --- |
| `Invalid environment settings` | A value in `.env` is missing or wrong. The message names it. |
| The log mentions privileged intents | Turn on both intents from step 1 and save. |
| `DISCORD_TOKEN was rejected by Discord` | Reset the token and paste the new one into `.env`. |
| `Unknown Guild` in the bootstrap script | The bot is not on the server yet, or `GUILD_ID` is wrong. |
| The bot does not give a role | Its role must be above that role in *Server Settings, Roles*. |
| Automod ignores your messages | It never checks the server owner, the board or moderators. Test with a second account. |
| A command reports an error ID | The details are in the `channels.bot_errors` channel and in the bot's log. |
