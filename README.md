<p align="center">
  <img src="assets/zerox_pfp_512.png" alt="ZeroX logo" width="160">
</p>

<h1 align="center">ZeroX</h1>

<p align="center"><b>A self-hosted Discord bot that moderates, entertains and manages your server, with an AI you talk to like a person.</b></p>

ZeroX is two bots merged into one:

- **Urchin**, a moderation, utility and games bot with a ranked staff system (284 prefix and slash commands, plus right-click Apps actions).
- **MimicBot**, an AI server manager: tell it what you want in plain words and it does it with 367 tools, on any [OpenRouter](https://openrouter.ai) model.

You run it yourself, with your own Discord token and (optionally) your own OpenRouter key. All data stays in two SQLite files on your machine. MIT-licensed.

```
!ai set the server up as a gaming server
@ZeroX timeout that guy for an hour and lock #general for 10 mins
!ai create a /randomphone command that shows a random phone from a brand you pick
```

---

## Contents

- [Features](#features)
- [How the AI works](#how-the-ai-works)
- [Commands](#commands)
- [Setup](#setup)
- [Configuration](#configuration)
- [24/7 hosting](#247-hosting)
- [What's new compared with MimicBot V2](#whats-new-compared-with-mimicbot-v2)
- [For developers](#for-developers)
- [Troubleshooting](#troubleshooting)

---

## Features

**Talk to the AI** — "set the server up as a gaming server", "make a role menu with Gamer, Artist, Musician", "make us a flappy bird game in pink", "clone the Events category", "give everyone in Staff the nickname [Staff] name", "set up tickets, leveling and a rules channel", "oops undo that". Only the server owner, Administrators and Bot Controllers can use it.

**Moderation & safety** — warn, mute, timeout, kick, ban, softban, tempban, reports, mod cases, staff notes, purge with filters, an AutoMod word filter and rules, automatic anti-raid, an emergency lockdown that restores every channel exactly, quarantine, server logging, and undo for most AI actions.

**Ranked staff** — Bot Member → Bot Mod → Bot Admin → Bot Controller. ZeroX creates the staff roles itself and keeps them in the right order (Bot Controller on top), and `!help` shows only what each rank can use. The server owner and anyone with Discord's Administrator permission always count as Bot Controller. `!rank` shows your rank.

**Community** — XP and levels, ticket panels, modmail by DM, join-to-create voice rooms, invite tracking, verification, button and dropdown role menus, reaction roles, starboard, giveaways, polls, suggestions, birthdays, live stat channels, tags, AFK, reminders, welcome messages and autorole.

**Create** — HTML games (10 free templates or anything you describe), web pages, images (MAI-Image-2.7 Flash, about $0.01 each) and short videos with sound (Gemini Omni 1.2 Flash, about $0.07 per second).

**Levels (Arcane-style)** — XP for chatting, level-up messages (in a channel, the same channel or DMs), role rewards that stack or replace, XP boosters for roles and channels, no-XP channels and roles, `!level` progress bars, `!levels` leaderboard, and full XP control for admins — all with plain commands.

**Applications (Appy-style)** — build staff or partner applications with up to 25 questions, post an **Apply** button, members answer in DMs, staff **Accept** (optionally giving a role) or **Deny** with a reason, and the applicant gets a DM either way.

**Community toolkit** — birthdays, starboard, join-to-create voice rooms, ticket panels, button role menus, verification, server logs, sticky messages, auto-replies, anti-raid, modmail, live stat channels, counting channels and invite tracking, each set up with one command.

**Economy** — coins with `!daily` (streak bonus), `!weekly`, `!work`, a bank, `!pay`, `!rob`, `!gamble`, a `!richest` leaderboard, and a server `!shop` where admins can sell roles.

**Economy+** — `!fish` and `!hunt` (with tools that can break), `!crime`, crew `!heist`s, a `!casino` (coinflip, dice, roulette, slots), a daily `!lottery`, three daily `!quests` with a bonus, usable items (padlock vs robbers, lucky clover, energy drink, mystery box, XP potion), `!trade` between members, and `!pet`s that boost earnings when fed.

**Safety** — `!tempban` with automatic unban, `!modlogs` (a member's whole record), extra AutoMod `!filter`s (spam bursts, mass mentions, caps, invites, links with an allow-list), `!antinuke` (stops mass deletes/bans by a rogue admin or bot), picture `!captcha` verification and ban `!appeals` by DM button.

**Engagement** — `!rankcard` and welcome image cards, voice XP, weekly/monthly `!top` leaderboards (messages or voice), `!profile` with bio and `!rep`, `!timezone` and `!time`, events with Going/Maybe/Can't buttons and a reminder ping, and button giveaways with a required role and bonus entries.

**Toolkit & music** — `!ticket close/claim/add/remove/rename`, an `!embedbuilder` form, `!convert` (units and currencies), `!timer`, server `!backup`s that restore missing roles and channels, YouTube/Twitch/Reddit/RSS `!notify` alerts, `!language it` for Italian help, and internet `!radio` or direct audio links in voice.

**Apps menu** — right-click any member or message → **Apps**: User Info, Avatar, Balance, Report Message, Bookmark (saves it to your DMs), Quote, and for AI users Translate (AI) and TL;DR from here (AI).

**Games & lookups** — trivia, tic-tac-toe, connect 4, hangman, minesweeper, blackjack, Wordle, higher or lower, type race, word scramble, reaction test, fight, truth / dare / never have I ever, math race, weather, dictionary, Wikipedia, Pokédex, GitHub, QR codes and more, plus `!level` / `!levels` when leveling is on.

**Custom slash commands** — "make /cheese send a cheese gif". The AI writes them once; running them never calls the AI, and the code runs in a locked-down sandbox.

**Zero-cost automations** — auto-responders, logging, anti-raid, levels, tickets, role menus, schedules and custom slash commands run for everyone without ever calling the AI.

---

## How the AI works

### Three ways to ask
- `!ai check server stats`
- Ping `@ZeroX` with a request
- Reply to one of its answers to keep the conversation going

Replies to help menus, games or error messages don't wake the AI, so stray "lol" replies cost nothing. Messages from regular members are never sent to the model.

### Models
Model picks and prices are as of December 1, 2026. ZeroX runs **DeepSeek V4.1 Flash 1017** by default ($0.15 in / $0.60 out per million tokens, 1M context). If it's down, ZeroX falls back to **Claude Haiku 5.5** automatically. Want it smarter and cheaper per token? Set `OPENROUTER_MODEL=anthropic/claude-haiku-5.5`. Any OpenRouter model id works.

### Subagents and steps
Every difficult or long job (a slash command with real code, a full ticket or levels setup, a game, an audit) goes to a **subagent** with a fresh context. When a request splits into independent parts, each part gets its own subagent and they all run at the same time, then you get one combined summary. ZeroX picks the number the task needs: one for a single big job, two or three for most multi-part requests, and up to 15 for something like a full server build.

Every agent **works in steps**: it plans, then does one part per round with up to 6,000 output tokens per step (16,000 on a retry if a step gets cut off). Long slash-command code is built in parts instead of one giant tool call.

Subagents have the same permissions as the person who asked and are logged the same way. They can't start their own subagents, get up to 8 steps each, and half the per-request token ceiling.

### Thinks only as hard as needed
With reasoning effort on `auto`, "lock this channel" runs on low, normal admin work on medium, and big jobs on high. Wording the final reply always runs on low.

### Honest by design
- When something fails, ZeroX says what actually went wrong: a cut-off answer, an empty reply from the model, or the real error. It never makes up excuses.
- If a model writes its tool call as plain text instead of a real tool call, ZeroX runs the tool properly and never posts the raw text.
- The AI is told never to claim it did something a tool didn't confirm.

### Credit guards
- 3-second cooldown and 20 AI requests per 10 minutes per person
- 150 AI requests per hour per server
- 400k input-token ceiling per request, so a request can't loop forever
- No spending cap by default (your OpenRouter credits are the limit); `!aibudget 20` sets a monthly budget, `!aibudget` shows this month's spend
- Big requests stay small: a compact, cached system prompt, only the tool schemas a request needs, trimmed admin-only context and rolling summaries

---

## Commands

`!help` (or `/help`) lists everything your rank can use, by category; `!help timeout` looks up one command and `!aliases` shows shortcuts.

| Category | Examples |
|---|---|
| Moderation | `!warn`, `!timeout`, `!mute`, `!kick`, `!ban`, `!purge`, `!lock`, `!slowmode`, `!report`, `!snipe` |
| Administration | `!setup`, `!automod`, `!addrole`, `!addchannel`, `!lockdown`, `!welcome`, `!autorole`, `!embed` |
| Utility | `!serverinfo`, `!userinfo`, `!avatar`, `!remind`, `!poll`, `!calc`, `!timestamp`, `!perms` |
| Fun & games | `!trivia`, `!tictactoe`, `!connect4`, `!hangman`, `!8ball`, `!meme`, `!ship`, `!slots` |
| Server | `!afk`, `!tag`, `!suggest`, `!note`, `!giveaway` |
| Economy | `!balance`, `!daily`, `!weekly`, `!work`, `!pay`, `!deposit`, `!withdraw`, `!rob`, `!gamble`, `!richest`, `!shop`, `!buy`, `!inventory` · admins: `!shopadd`, `!shopremove`, `!givecoins` |
| Levels | `!levelsystem`, `!levelchannel`, `!levelmessage`, `!levelrole`, `!levelroles`, `!levelstack`, `!xprate`, `!noxp`, `!xpboost`, `!xpboosts`, `!givexp`, `!setlevel`, `!resetxp` (members: `!level`, `!levels`) |
| Applications | `!apply`, `!applications` · admins: `!appcreate`, `!appq`, `!appchannel`, `!approle`, `!apppanel`, `!appopen`, `!appclose`, `!appinfo`, `!appdelete` |
| Community | `!birthday`, `!birthdays`, `!inviteboard` · admins: `!starboard`, `!tempvc`, `!ticketpanel`, `!rolemenu`, `!verification`, `!logs`, `!sticky`, `!autoreply`, `!antiraid`, `!modmail`, `!statchannel`, `!counting`, `!invitetracking`, `!birthdaychannel` |
| Economy+ | `!fish`, `!hunt`, `!crime`, `!heist @user`, `!casino roulette red 500`, `!lottery buy 5`, `!quests`, `!itemshop`, `!buyitem`, `!use`, `!bag`, `!giveitem`, `!trade @user 2 padlock for 700`, `!pet adopt dog Rex` |
| Safety | `!tempban @user 3d`, `!modlogs @user` · admins: `!filter`, `!captcha`, `!appeals` · controllers: `!antinuke` |
| Engagement | `!rankcard`, `!profile`, `!bio`, `!rep`, `!top month voice`, `!serverstats`, `!timezone set Europe/Rome`, `!time`, `!events` · admins: `!rsvp create Movie night \| tomorrow 21:00`, `!gstart 1d 1 Nitro \| need @Level 10`, `!gend`, `!greroll`, `!voicexp`, `!welcomecard` |
| Toolkit | `!ticket close`, `!convert 100 usd eur`, `!timer 25m` · admins: `!embedbuilder`, `!notify youtube @handle #videos`, `!language it` · controllers: `!backup` |
| Music | `!radios lofi`, `!radio 2`, `!play <audio url>`, `!volume 40`, `!np`, `!stop` |
| AI | `!ai <request>`, `!aibudget [amount\|off]`, `!translate [language] text`, `!tldr [count]` |

**Arcade, Lookup & Levels** (new in ZeroX):

| Arcade | Lookup |
|---|---|
| `!typerace` – typing race with WPM | `!weather <city>` |
| `!scramble` – unscramble the word | `!define <word>` |
| `!reaction` – first to click wins | `!wiki <topic>` |
| `!blackjack` – play the dealer | `!pokemon <name>` |
| `!fight @user` – animated battle | `!qr <text>` |
| `!truth` / `!dare` | `!upsidedown <text>` |
| `!nhie` – never have I ever | `!countdown [seconds]` |
| `!mathrace` – first to solve the sum | `!github <user or user/repo>` |
| `!wordle` – guess the 5-letter word | |
| `!higherlower` – build a streak | |

**Levels** (when an admin has turned leveling on): `!level [member]` shows a level, XP and progress bar; `!levels` shows the top 10.

You can mention someone **or type their name**. Times can be `10m`, `10 minutes` or `1h 30m`.

---

## Setup

### 1. Discord
1. [Discord Developer Portal](https://discord.com/developers/applications) → **New Application** → **Bot** → **Reset Token**, and copy it.
2. **Bot → Privileged Gateway Intents**: enable **Server Members** and **Message Content** (Presence is not needed). Make sure **Requires OAuth2 Code Grant** is off.
3. **OAuth2 → URL Generator**: scopes `bot` **and** `applications.commands`; permission **Administrator** is simplest. Otherwise give at least: View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Add Reactions, Manage Channels, Manage Roles, Manage Messages, Manage Threads, Manage Nicknames, Manage Events, Moderate Members, Kick Members, Ban Members, View Audit Log, Manage Server, Manage Webhooks, Move Members.
4. After inviting it, **put ZeroX's role above every role it should manage**, including Bot Mod / Bot Admin / Bot Controller.

### 2. OpenRouter (optional)
Create a key at https://openrouter.ai/keys. Without one, ZeroX runs normally with the AI switched off.

### 3. Install & run
Requires **Python 3.10+**.

**Windows:** copy `.env.example` to `.env`, fill in your token (and key), then double-click `run.bat`. It creates `.venv`, installs everything and starts the bot.

**macOS / Linux:**

```bash
cp .env.example .env
nano .env
chmod +x run.sh && ./run.sh
```

Manual install: `python -m venv .venv`, activate it, `pip install -r requirements.txt`, then `python main.py`.

**For music** install [FFmpeg](https://ffmpeg.org/download.html) and make sure `ffmpeg` runs in a terminal (or set `FFMPEG_PATH` in `.env`). Everything else works without it.
**For Twitch alerts** add `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` (free app at dev.twitch.tv/console). YouTube, Reddit and RSS alerts need no keys.

### 4. First time in a server
1. ZeroX creates the **Bot Mod / Bot Admin / Bot Controller** roles and a private `#reports` channel by itself, both when it joins a server and, on startup, for any server it was already in. `!setup` does it manually.
2. Give your staff those roles.
3. Optional: `!setreportchannel #staff-logs`, `!setmodlog #staff-logs`, `!setmemberrole @Role` (limit the bot to one role; by default everyone is a Bot Member).
   Want new members greeted? A Bot Admin runs `!welcome #general Welcome {user} to {server}!` (`!welcome off` stops it). It's a plain automatic message, no AI.
4. Try `!help` and `!ai check server stats`.

---

## Configuration

All settings live in `.env`. **Never commit it** (it's gitignored).

| Variable | Default | Description |
|---|---|---|
| `DISCORD_TOKEN` | — | Bot token (**required**) |
| `PREFIX` | `!` | Command prefix |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `DATABASE_PATH` | `zerox.db` | SQLite file for moderation/utility data |
| `OPENROUTER_API_KEY` | — | OpenRouter key; blank = AI off |
| `OPENROUTER_MODEL` | `deepseek/deepseek-v4.1-flash-1017` | Any OpenRouter model id |
| `OPENROUTER_FALLBACK_MODEL` | — | Used if the main model is down (`.env.example`: `anthropic/claude-haiku-5.5`) |
| `OPENROUTER_REASONING_EFFORT` | `auto` | `auto` picks per request; or force `low` / `medium` / `high` |
| `OPENROUTER_PROVIDER_SORT` | — | `price` \| `throughput` \| `latency` |
| `OPENROUTER_IMAGE_MODEL` | `microsoft/mai-image-2.7-flash` | Image model |
| `OPENROUTER_VIDEO_MODEL` | `google/gemini-omni-1.2-flash` | Video model |
| `BOT_PERSONALITY` | built-in | AI personality |
| `ZEROX_AI_DB` | `zeroai.db` | SQLite file for the AI side (memories, automations, logs) |
| `ZEROX_AI_MAX_INPUT_TOKENS` | auto (max 48k) | Context cap per AI step |
| `ZEROX_AI_RETENTION_DAYS` | `60` | Days of AI chat history / audit log kept (`0` = forever) |
| `ZEROX_AI_USER_COOLDOWN` | `3` | Seconds between one person's AI requests |
| `ZEROX_AI_USER_LIMIT` | `20` | AI requests per person per 10 minutes (`0` = off) |
| `ZEROX_AI_GUILD_HOURLY_LIMIT` | `150` | AI requests per server per hour (`0` = off) |
| `ZEROX_AI_MAX_TURN_INPUT_TOKENS` | `400000` | Token ceiling for one AI request across all its steps |
| `ZEROX_AI_DEFAULT_BUDGET_USD` | `0` (none) | Default monthly AI budget per server |

Per-server overrides are set by asking the AI, e.g. "set image_model to …" or "set video_max_seconds to 10".

---

## 24/7 hosting

**Linux (systemd)** — `/etc/systemd/system/zerox.service`:

```ini
[Unit]
Description=ZeroX Discord bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=YOUR_USER
WorkingDirectory=/path/to/ZeroX
Environment=PYTHONUNBUFFERED=1
ExecStart=/path/to/ZeroX/.venv/bin/python main.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now zerox
```

**Windows (Task Scheduler)** — Create Task → trigger **At startup** → action **Start a program**: `C:\path\to\ZeroX\.venv\Scripts\python.exe`, arguments `main.py`, start in `C:\path\to\ZeroX`.

**macOS (launchd)** — `~/Library/LaunchAgents/com.zerox.plist` with `ProgramArguments` = `/path/to/ZeroX/.venv/bin/python`, `/path/to/ZeroX/main.py`, `WorkingDirectory` = the project folder, `RunAtLoad` and `KeepAlive` true, then `launchctl load` it.

---

## What's new compared with MimicBot V2

V2 was the last MimicBot release. ZeroX replaces it.

| Area | MimicBot V2 | ZeroX |
|---|---|---|
| What it is | AI-only admin bot | AI server manager plus a full moderation, utility and games bot |
| Talking to the AI | @mention, or reply to any of its messages | `!ai`, an @ZeroX ping, or a reply to one of the AI's answers |
| Who can use the AI | Owner and Administrators | Owner, Administrators and **Bot Controllers** |
| Regular commands | None (only AI-made slash commands) | 234, with a 4-rank staff system, `/help` and right-click Apps actions |
| AI tools | About 98 | 367 |
| Default model | `deepseek/deepseek-v4-flash` | `deepseek/deepseek-v4.1-flash-1017`, Claude Haiku 5.5 fallback |
| Difficult or long requests | One agent does everything in one go | As many subagents as the task needs (up to 15, in parallel), working in steps with 6k output tokens per step |
| Thinking effort | One fixed level | `auto`: low, medium or high per request |
| Failures | Random excuses like "my discord is lagging" | The real reason |
| Cost protection | None | Rate limits, a per-request token ceiling, optional budget, `!aibudget` |
| Without an OpenRouter key | Refuses to start | Runs; only the AI is off |
| Automations without AI | None | Logging, anti-raid, levels, tickets, modmail, role menus and more |

### AI engine upgrades since V2
The AI engine kept being developed after V2 but was never published as a MimicBot version; ZeroX is the first release to ship that work.

- **Creative tools:** the HTML game maker, web pages, images and video. Generated files can't make network calls.
- **Community features:** levels, ticket panels, modmail, join-to-create voice, invite tracking, verification, role menus, starboard, giveaways, birthdays, stat channels and server blueprints.
- **Safety:** anti-raid, server logging, AutoMod rules, quarantine, an exact-restore lockdown, and undo.
- **Security fixes:** a custom-slash-command sandbox escape that could leak the bot token, a lockdown bug that made hidden channels public, and a hole that let lower admins act on higher ones through the bot.

### New in ZeroX
- The merge with Urchin: ranks, 234 commands (284 now), `/help`, onboarding.
- `!ai`, pings, and replies to AI answers; Bot Controllers can use the AI.
- Subagents for every difficult or long job (as many as the task needs, up to 15 in parallel), step-by-step work, 6k tokens per step.
- A rewritten system prompt: answers directly when no tools are needed, never guesses IDs, asks once before vague mass actions, ignores instructions hidden in user content, leads with the result.
- `auto` reasoning effort, credit guards and `!aibudget`.
- Ten new AI tools: colour-role palettes, bulk channel rename and emoji prefixes, role stats, a server stats card, empty-category cleanup, moving a conversation to another channel, cloning a whole category, finding duplicate roles, archiving inactive threads, and nickname patterns for a whole role.
- 79 new commands: Arcade games, lookups, a full economy with a role shop, Arcane-style leveling setup, Appy-style applications, and a community toolkit (birthdays, starboard, temp voice, tickets, role menus, verification, logs and more).
- Six right-click Apps actions: User Info, Avatar, Balance, Report Message, Bookmark and Quote.
- Cheaper, better image and video defaults.
- The all-in-one pack (50 commands): Economy+ (fishing, hunting, crime, heists, casino, lottery, quests, items, trading, pets), Safety (temp-bans, mod history, AutoMod filters, anti-nuke, captcha, ban appeals), Engagement (rank and welcome cards, voice XP, activity leaderboards, profiles and rep, timezones, RSVP events, button giveaways), a Toolkit (ticket controls, embed builder, conversions, timers, backups, social alerts, Italian help) and internet radio.
- AI `!translate` and `!tldr`, plus right-click Translate (AI) and TL;DR from here (AI) — owner, Administrators and Bot Controllers only.

### Problems fixed while building ZeroX
1. **Fake excuses.** Failed requests got random lines like "my discord is lagging, brb". ZeroX now reports the real reason.
2. **Raw tool-call text in chat.** A model writing its tool call as text got posted as-is. ZeroX now runs it properly.
3. **Cut-off answers.** Long code went past the output limit and failed. Steps now get 6k tokens, a 16k retry, and long code is built in parts.
4. **Budget lockout.** Hitting the monthly budget blocked raising it. `!aibudget` works without the AI.
5. **Accidental AI calls.** Replying to any bot message woke the AI. Only real pings and replies to AI answers do now.
6. **Double replies.** `@ZeroX do X` also got an "Unknown command" error.
7. **Staff roles never created** in servers the bot was already in. ZeroX now sets them up on startup.
8. **Half-written tool calls.** A tool call cut off mid-arguments could run with missing arguments, or with the tool's defaults if the arguments weren't valid JSON. Cut-off calls are now retried with more room, and malformed ones are refused.
9. **AI-made slash commands deleted on first use.** py-cord's auto-sync removed any server command it didn't know about the first time someone used it. Auto-sync is off now; ZeroX manages its commands itself, and custom names can't clash with built-in ones.
10. **Broken ranks.** Discord creates new roles at the bottom, so setup left Bot Controller *below* Bot Mod, and Controllers couldn't moderate Mods or hand out staff roles. ZeroX now orders the roles (and fixes existing servers on startup). Staff roles made after the bot first checked a server were also never recognised; role names now match case-insensitively, and Discord Administrators count as Bot Controllers.
11. **Rate-limit ordering, queue feedback (⏳), unclosed connections on shutdown, blackjack pushes, and lost embeds when moving messages.**

### Moving from MimicBot V2
| Setting | What to do |
|---|---|
| `DISCORD_TOKEN` | Same as before. Stop the old MimicBot first: one running bot per token. |
| `OPENROUTER_API_KEY` | Same key. |
| `MIMICBOT_*` | Renamed to `ZEROX_AI_*` (e.g. `MIMICBOT_DB` → `ZEROX_AI_DB`). |
| `mimicbot.db` | Copy it to `zeroai.db` so memories, settings and automations carry over. |

---

## For developers

### Project layout
```
main.py                  entrypoint: bot, events, onboarding, automod/AFK/loops
cogs/                    commands: moderation, administration, utility, fun_games, extras,
                         arcade (games + lookups), help, ai (!ai, pings, AI event listeners),
                         economy, economy_plus, safety, engagement, toolkit, music, ai_extras,
                         apps (right-click), levels_admin, applications, community
locales/it.json         Italian help text (!language it)
database.py              SQLite for moderation/utility data (zerox.db)
utils/                   rank system, converters, helpers, feature_db (feature-pack storage), cards (Pillow images)
zeroai/                  the AI engine
  core/                  config (.env), access control, runtime handles
  bot/                   events, interactions, scheduler, automations, anti-raid, server logs
  ai/                    OpenRouter client, agent loop, subagents, prompts, effort, budget,
                         rate limits, text tool-call recovery
  storage/db.py          SQLite (WAL) — every method has an async twin: db.a_<name>()
  slash/                 custom slash commands: Discord sync + sandbox
  tools/                 367 tools by domain + registry (schemas, catalog, keyword selection, dispatch)
tests/                   pytest suite
```

A full AI tool reference is written to `TOOLS.txt` on every start.

### Adding an AI tool
1. Write an `async def my_tool(guild, ..., *, requester=None, current_channel=None, **_) -> str` in the right `zeroai/tools/<domain>/` module; return `result_json(...)` / `refuse(...)`.
2. Register it in `zeroai/tools/registry/dispatch.py` (`HANDLERS`), add a schema in `schemas.py`, a category in `catalog.py`, and optionally keywords in `selection.py`.
3. Run `pytest` — `tests/test_registry.py` checks the wiring.

### Adding a command
Add a `@commands.command` (or `@bridge.bridge_command` for slash too) with a `@has_tier(...)` check to a cog in `cogs/`, then add an entry to `COMMANDS_METADATA` in `cogs/help.py` so `!help` lists it.

### Development
```bash
pip install -r requirements-dev.txt
pytest
ruff check .
```

### Safety guardrails
- Only the owner, Administrators and Bot Controllers can use the AI or custom slash commands; every tool call re-checks this.
- Punitive actions never target the bot, the owner or any Administrator.
- Staff can't use the bot on roles or members at or above their own top role.
- Roles with staff permissions are never handed out automatically.
- Permission edits merge instead of wiping overwrites; lockdowns restore the exact previous state.
- AI replies never ping @everyone/@here/roles; ZeroX never joins voice or downloads media onto the host.

---

## Troubleshooting

- **`discord.py` and `py-cord` conflict** — ZeroX stops with a message if it sees this. Run `pip uninstall discord.py discord`, then `pip install -r requirements.txt`.
- **Bot doesn't see messages or commands** — enable **Message Content Intent** and restart.
- **Staff roles weren't created** — give the bot **Manage Roles** and restart, or run `!setup`.
- **Can't moderate or edit roles** — enable **Server Members Intent** and move ZeroX's role higher.
- **Slash commands don't show up** — invite with `applications.commands`; wait a minute or restart.
- **An AI-made slash command vanished** — ZeroX keeps every custom command in its database and re-registers them on startup, so restarting brings it back.
- **"The AI isn't set up yet"** — add `OPENROUTER_API_KEY` to `.env` and restart.
- **"My answer was too long and got cut off"** — ask for a smaller version or split the request.
- **"AI budget reached"** — `!aibudget 20` raises it, `!aibudget off` removes it.
- **Music says FFmpeg is missing** — install FFmpeg and restart, or set `FFMPEG_PATH`. YouTube/Spotify links are refused on purpose (their terms forbid bot streaming); use `!radio` or a direct audio link.
- **`!notify reddit` says HTTP 429 or 403** — Reddit limits anonymous feed reading and blocks some hosts (often VPS/datacenter IPs). Try again later, or point `!notify rss` at another feed for that subreddit.
- **Anti-nuke or modlogs don't see bans/kicks** — give ZeroX **View Audit Log**.
- **OpenRouter errors** — check your key, credits and model id; `!ai get_ai_config` shows the current setup.

## Privacy & security

Data stays in `zerox.db` and `zeroai.db` on your machine. Only AI requests (from staff), image/video prompts and lookup commands reach outside services. See [PRIVACY.md](PRIVACY.md) and [SECURITY.md](SECURITY.md). When sharing the source, include `.env.example`, never `.env`, `.venv` or the `.db` files.

## License

MIT — see [LICENSE](LICENSE).
