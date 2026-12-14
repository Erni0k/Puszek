# Suggestions

Set `channels.suggestions` to turn the module on.

| Command | Level | What it does |
| --- | --- | --- |
| `/suggest` | everyone | Opens a form for the suggestion and optional details. The bot posts the suggestion in `channels.suggestions` with **For** and **Against** buttons and opens a discussion thread under it. Each member can send 3 suggestions per hour. |
| `/suggestion status number status [comment]` | moderator | Sets the status to approved, rejected or in progress. The bot shows the status and comment on the suggestion and in its thread, sends the author a DM and logs the change in `channels.mod_log`. |

Each member has one vote. Clicking the other button changes the vote, and clicking the
same button again removes it. The message shows the number of votes for and against.
Approved and rejected suggestions take no more votes. Suggestions in progress stay open
for voting.

Every option with its limits is in the [command reference](../commands.md#suggestions).
