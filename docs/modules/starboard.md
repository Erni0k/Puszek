# Starboard

Set `channels.starboard` to turn the module on. When a message gets
`starboard.threshold` star reactions, the bot copies it to the starboard as an embed with
the author, the text, the first image and a link to the original. The default threshold
is 3. The bot updates the star count above the copy when reactions change. If the count
falls below the threshold or someone deletes the original, the bot deletes the copy.

- The author's own star does not count.
- Messages in private channels, private threads and NSFW channels never reach the
  starboard. A channel is private when `@everyone` cannot see it.
- Messages in the starboard itself and in `starboard.ignored_channels` never reach the
  starboard either. That list takes channel or category IDs.
- The bot skips a thread when it skips the thread's parent channel.
- `starboard.emoji` sets the reaction that counts as a star. The default is ⭐. Write a
  custom emoji as `<:name:id>`.
- Admins can change the threshold with `/config set starboard.threshold`.
