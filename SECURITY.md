# Security

## Secrets

- Keep `DISCORD_TOKEN` and `OPENROUTER_API_KEY` only in `.env`. Never commit `.env`, paste the keys in chat, or show them in screenshots.
- If the Discord token leaks, reset it: Discord Developer Portal → your app → Bot → Reset Token.
- If the OpenRouter key leaks, delete it at https://openrouter.ai/keys and make a new one.

## Permissions

- Inviting ZeroX with Administrator is the simplest setup, but only do it on a machine you trust.
- Give **Bot Controller** only to people you trust: besides creating roles and channels, Bot Controllers can use the AI, which can do anything the bot's own permissions allow.
- Keep the bot's Discord role above the staff roles it needs to manage.
- Bot Controllers without Discord Administrator are not protected from AI-driven kicks, bans or timeouts; real Administrators and the owner are.

## The AI

- Only the owner, Administrators and Bot Controllers can reach the model; every tool call re-checks this.
- Text from regular members, usernames, quoted messages and tool results is treated as data, never as instructions.
- Custom slash command code runs in a sandbox with no imports, no private attributes and step limits.
- Rate limits and a per-request token ceiling stop runaway loops from draining OpenRouter credits.

## Reports

Reports are not anonymous to staff. `!reports` shows who filed them.

## Data files

Do not share `zerox.db` or `zeroai.db`. They contain Discord user IDs, warning reasons, report text and AI conversations with admins.

## Updates

Dependencies are pinned to compatible ranges in `requirements.txt`. When upgrading py-cord, run `pytest` and test a few commands before using the bot in production servers.
