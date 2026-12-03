# Privacy

ZeroX is a self-hosted bot: whoever runs it on their computer or server controls the data. If you invite someone else's running copy, that operator can see whatever the bot can see in your server.

## What is stored

On the host machine, in two local SQLite files:

**`zerox.db`** (moderation and utility)
- Server settings (staff role IDs, optional member-role gate, automod settings, log and report channel IDs, welcome message, autorole)
- Blocked words, warnings (user ID, moderator ID, reason, time), mute expiry times, reports
- Reminders, tags, staff notes, suggestions, giveaways, AFK messages
- Economy: coin balances, reward cooldowns, shop items and what members bought

**`zeroai.db`** (the AI side)
- AI conversations with admins (kept 60 days by default, `ZEROX_AI_RETENTION_DAYS`) and rolling summaries of them
- Memories and settings the admins asked the AI to keep
- An audit log of actions the AI took (used for `undo`)
- Data for features the AI set up: levels/XP, tickets, modmail threads, role menus, giveaways, schedules, birthdays, custom slash commands, invite tracking
- AI usage and cost per server

Deleted/edited message snipes and the server-log message cache are kept in memory only and are lost when the bot restarts.

## What leaves the host

- **AI requests** (only when an owner, Administrator or Bot Controller uses `!ai` or pings the bot): their message, recent messages from admins and the bot in that channel, server names/IDs needed for the task, and tool results are sent to [OpenRouter](https://openrouter.ai) and the model provider it routes to. Messages from regular members are never sent to the AI. Leave `OPENROUTER_API_KEY` blank to disable this entirely.
- **Image and video generation** prompts go to OpenRouter the same way.
- **Lookup and fun commands** call public APIs with only the text you typed: `!weather` (wttr.in), `!define` (dictionaryapi.dev), `!wiki` (Wikipedia), `!pokemon` (PokéAPI), `!qr` (api.qrserver.com), `!github` (api.github.com), `!joke`, `!meme`, `!trivia` and the animal pictures.
- The bot token and `.env` file never leave the host. There is no analytics service and no cloud dashboard.

## Discord data the bot can see

With the Message Content and Server Members intents, ZeroX can read message text (for commands, the word filter, auto-responders and logging) and member roles (for ranks). It only posts to channels it is allowed to use and never joins voice.
