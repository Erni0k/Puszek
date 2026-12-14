# Knowledge base

Tags replace Carl-bot tags. `/tag <name>` posts the tag in the channel, and Discord
suggests names while you type. Tag content never pings anyone. The bot shows user and
role mentions and `@everyone` as plain text.

- `/tags add <name>` and `/tags edit <name>` (moderator) open a form for the content. A
  tag holds up to 2000 characters of Discord markdown. Names are lower case and have 1 to
  32 characters: letters a-z, digits, `-` and `_`.
- `/tags delete <name>` (moderator) deletes a tag. The bot logs every change with the
  content to `channels.mod_log`.
- `/tags list` shows all tag names.

`/resources [category]` shows link lists from `knowledge.resources` in `config.yaml`.
Without a category it lists the categories. Links must use HTTPS:

```yaml
knowledge:
  resources:
    - name: Web
      links:
        - title: "PortSwigger Web Security Academy"
          url: "https://portswigger.net/web-security"
          description: "Free web security labs"   # optional
```

Every option with its limits is in the [command reference](../commands.md#knowledge).
