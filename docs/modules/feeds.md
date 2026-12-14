# Feeds

The feeds module posts security news and known exploited vulnerabilities and looks up
CVEs. It makes every request through the shared HTTP client, so every host must be in
`http.allowed_domains`.

- **News.** Every `feeds.rss_interval_minutes` (default 30) the bot reads each feed in
  `feeds.rss` and posts new entries to `channels.news`, oldest first. It posts at most
  `feeds.max_entries_per_feed` (default 5) per feed and check, and the rest wait for the
  next check. The bot matches entries by GUID, or by link when there is no GUID, and
  stores them in the database, so a restart does not repost them. On the first check of a
  feed the bot only stores the current entries, so adding a feed does not flood the
  channel.
- **CISA KEV.** Every `feeds.kev_interval_hours` (default 6) the bot reads the
  [KEV catalog](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) and posts
  new entries to `channels.cve_alerts`. It posts at most `feeds.max_kev_per_check`
  (default 10) per check. On the first check it only stores the catalog.
- **`/cve <id>`** shows the score, vector, CWE, KEV status and references of a CVE from
  the [NVD API](https://nvd.nist.gov/developers). The ID must look like `CVE-2021-44228`.
  The bot caches answers for `feeds.cve_cache_hours` (default 24). The NVD allows 5
  requests per 30 s without a key, and the bot keeps to that limit for the whole server.
  `NVD_API_KEY` in `.env` raises the limit to 50. Each member can also look up 3 CVEs per
  30 s.
- **`/cve-alerts subscribe <keyword>`** sends a DM when a new KEV entry matches the
  keyword. The bot matches whole words, ignores case and searches the CVE ID, vendor,
  product, name and description. It sends the DMs even when `channels.cve_alerts` is not
  set. Members need DMs from server members turned on. `/cve-alerts unsubscribe` and
  `/cve-alerts list` manage the keywords, at most `feeds.max_subscriptions_per_user`
  (default 10) per member.
- **`/feeds status`** (moderator) shows the channels, the last check of each source and
  any feed host missing from `http.allowed_domains`.

Set `channels.news` and `channels.cve_alerts` with `/config set`. An empty
`channels.news` turns news off, and `feeds.kev_url: null` turns KEV off.

## Adding an RSS feed

1. Add the feed to `feeds.rss` in `config.yaml`. The bot shows the name under each post,
   so it must be unique. The URL must use HTTPS:

   ```yaml
   feeds:
     rss:
       - name: Zaufana Trzecia Strona
         url: "https://zaufanatrzeciastrona.pl/feed/"
   ```

2. Add the feed's host, for example `zaufanatrzeciastrona.pl`, to
   `http.allowed_domains`. If the feed redirects, add the host it redirects to as well.
   The HTTP client refuses redirects to plain HTTP, so use the final HTTPS URL.
3. Restart the bot. `/feeds status` shows the new feed after its first check. That check
   only stores the current entries, and the bot posts new entries from the next check on.

The bot reads feeds with feedparser, so RSS and Atom both work. It skips feeds larger than
2 MB.

Every option with its limits is in the [command reference](../commands.md#feeds).
