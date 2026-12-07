# Security Policy

## Reporting a vulnerability

Please do **not** open a public issue for security problems.

Report vulnerabilities privately using GitHub's
[private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
("Report a vulnerability" in the repository's **Security** tab), or contact a club board
member directly on Discord.

Please include:

- a description of the issue and its impact,
- steps to reproduce or a proof of concept,
- the affected version or commit.

We aim to acknowledge reports within 7 days and to fix confirmed issues as quickly as
possible. Please give us reasonable time to fix the problem before disclosing it.

## Scope

In scope: this repository's code, its Docker setup and CI configuration.
Out of scope: Discord itself, third-party services, and social engineering of club members.

## If a token leaks

If the bot token is exposed, reset it immediately in the Discord Developer Portal
(Bot -> Reset Token), update `.env`, and restart the bot.
