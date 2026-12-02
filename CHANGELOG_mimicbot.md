# MimicBot engine changelog (unreleased)

MimicBot V2 was the last published MimicBot release. The work below was done on the AI engine after V2 and was never released as a MimicBot version; it ships for the first time in ZeroX. The "4.x" numbers are internal development labels, not releases.

## 4.1.0 — creative & community upgrade (42 new tools, 356 total)

- **Video generation** (`generate_video`, `list_video_models`) on OpenRouter's async video API:
  submit → poll → download → post as .mp4. Default `minimax/hailuo-3-max`, set via
  `OPENROUTER_VIDEO_MODEL` in .env. Duration/resolution/aspect ratio are snapped to the nearest values the model supports; per-clip
  length cap, daily per-server limit, budget check, Discord upload-size check, cost shown on the post.
- **Image generation** moved to the dedicated `/api/v1/images` endpoint (legacy chat route as a
  fallback); default `qwen/qwen-image-2.1-turbo`, set via `OPENROUTER_IMAGE_MODEL` in .env; aspect ratio, quality, and up to 4 images per call.

- **HTML game maker**: `create_html_game` (10 built-in templates rendered instantly for free, or any
  game described in plain English, built by the AI in the background), `edit_html_game` (plain-English
  changes), version history with `post_html_game` / `revert_html_game`, `list_html_games`,
  `delete_html_game`, `list_game_templates`. Templates were syntax-checked with Node and play-tested in
  a browser. Every generated file gets a no-network Content-Security-Policy and remote scripts stripped.
- **Web page maker** (`create_html_page`): any single-file page or mini app, not just games.
- **AI moderation assist**: `ai_scan_messages`, `ai_review_member` (report-only, message text passed
  as quoted data in a tool-less call), `member_profile` dossier.
- **XP & levels**: `setup_leveling`, `set_level_role`, `get_rank`, `xp_leaderboard`, `set_member_xp`, `reset_xp`, …
- **Ticket panels** with buttons, **modmail** via DMs, **join-to-create voice rooms**, **invite tracking**.
- **Server blueprints**: build a whole server layout (gaming/community/study/creator/support/minimal).
- Counting & auto-react channels, `schedule_message`, `send_link_buttons`, `pick_random_member`,
  `dehoist_members`, `get_poll_results`, `list_giveaways`, `diff_server_template`.
- OpenRouter client: per-call timeouts/temperature, long-output generation, image-output models.

## 4.0.0 — the overhaul

Every module was read and reviewed. Bugs are grouped by severity; each line says what
actually went wrong before the fix.

### Critical (security / data loss)

- **Slash-command sandbox escape → code execution on the host + bot token leak.**
  `random` was exposed (`random._os.system(...)`), and `send()` returned live
  `discord.Message` objects (`msg._state.http.token`). The regex blocklist is replaced
  by an AST validator (no imports, no `_` names/attributes, no frame/code attributes,
  no `str.format` traversal, allow-listed builtins), a `random` shim, plain-data return
  values, and loop/call/comprehension tick budgets so `while True: pass` can't freeze
  the bot. 36 escape/regression tests in `tests/test_sandbox.py`.
- **`lockdown_server` made hidden channels public.** It replaced the whole @everyone
  overwrite with `send_messages=False`, wiping `view_channel=False`. Now merges bits,
  records each channel's previous values, saves the record *before* editing, and
  `unlockdown_server` restores the exact previous state.
- **`archive_channel` made hidden channels public** (same overwrite-replacement bug).
- **Lower admins could act on higher admins / roles through the bot.** Added a
  requester-hierarchy gate to every role-management check (via a request-scoped
  `CURRENT_REQUESTER`), and `unrank` / `strip_roles` now refuse to touch staff at or
  above the requester (they used the "add a role" gate before).
- **`set_autorole` accepted Administrator roles** — every new joiner (raiders
  included) would get admin. Autorole, reaction roles, role menus and verification now
  refuse any role with staff permissions, and the check is repeated at runtime.
- **`delete_invite` could delete another server's invite** via a raw HTTP fallback.
- **Template restore rebuilt private channels as public** (overwrites were never saved).
  Templates now store role overwrites, types (forum/stage/announcement), slowmode, nsfw.
- **Moving the DB module would have created a fresh, empty database** (path math) —
  paths now come from a single `PROJECT_ROOT`.

### Major

- `undo_last_action` picked read-only tools ("can't reverse list_channels"), undid
  created channels/roles **by name** (could delete an unrelated older one), flip-flopped
  on repeated undos, and "restored" slowmode/settings to 0/deleted. Rewritten: ids +
  previous values come from the logged result, undos are marked so they're never
  re-undone, and `list_undoable_actions` was added.
- Re-quarantining a member overwrote their saved roles with just `[Quarantined]`.
- Quarantine role was only denied on text channels (voice/forums stayed open).
- Bulk tools (`bulk_role_add/remove`, mass kick/ban, lockdown, raid mode, template
  restore) hit the 25s tool timeout mid-way and were cancelled half-done. They now run
  in parallel where Discord allows it, use `bulk_ban`, or run in the background and
  report back when finished.
- The usage budget (`set_usage_budget`) was never enforced. It now blocks AI replies
  when the month's spend reaches the budget (automations keep working).
- `set_model` saved unknown model ids, breaking every later request in that server.
- `import_server_config` crashed on the output of `export_server_config` (list vs dict).
- `modlog_digest` crashed (`KeyError: moderator_name`) and ignored `days`.
- Scheduled tools that crashed were re-queued and re-run every 20s forever; reminders /
  temp actions for a guild the bot left retried forever. Retries now give up after 3
  days, and scheduled-tool results are posted back in the channel.
- Birthday messages were re-posted on every restart the same day; Feb 29 birthdays
  were never celebrated.
- Recurring announcements drifted later every run and retried failures every 20s.
- The prompt used the **oldest** unsummarized conversation turns instead of the newest.
- Conversation turns with identical timestamps came back in random order.
- Two background summarizers could run for the same channel at once (double cost).
- The per-turn read cache served stale results after a write in the same turn
  (`list_roles` → `create_role` → `list_roles`).
- Parallel tool calls raced ("create role X" + "give X to Bob" in one round).
- Bot replies could ping @everyone/@here/roles if the model wrote them.
- `delete_channel` with no channel argument deleted the channel you were talking in.
- `purge_messages` counted (and deleted) the admin's own command message.
- Reaction role / starboard handlers fetched the message on every reaction (now only
  for the star emoji); two quick stars could double-post to the starboard.

### Minor

- OpenRouter retry backoff got *shorter* each attempt (`0.8 ** attempt`).
- Blocking DNS lookups (`getaddrinfo`) ran on the event loop for every media URL.
- Keyword tool selection used substring matching: "ai" matched "wait"/"again",
  "ban" matched "urban" — attaching dozens of useless schemas (tokens) per request.
- Ambiguous role names silently picked the first match.
- `tools/inspect.py` / `tools/select.py` shadowed the stdlib `inspect` / `select`.
- `set_setting` reserved-key check could be bypassed with spaces ("raid mode").
- Memory search treated `%` / `_` as wildcards.
- FAQ upsert returned a bogus id on update; macro names weren't normalized on save.
- `create_regex_automod` accepted an empty action list (Discord 400).
- `crosspost_message` accepted messages outside announcement channels.
- Unarchiving a thread never worked (archived threads aren't cached).
- Thread lookups picked the first partial name match.
- `create_invite` passed out-of-range max_age / max_uses.
- `edit_server` accepted AFK timeouts Discord rejects.
- `server_stats` reported everyone offline (needs the Presence intent it doesn't have).
- `server_health_audit` mis-read enum strings ("no_role" matched "no").
- `find_inactive_channels` made one API call per channel (now zero).
- Giveaway rerolls could re-pick the previous winner; end time showed raw seconds.
- Slowmode / ban message-deletion durations didn't accept "30s"/"1d".
- `edit_channel`/`create_channel` slugged voice/stage names ("My VC" → "my-vc").
- `clear_channel_permission_overwrites` could remove the bot's own overwrite.
- `on_ready` re-ran setup (slash re-sync, loops) on every gateway resume.
- Exports dumped thousands of tokens into the AI context; they're now uploaded as files.
- Config warned about an *optional* `BOT_PERSONALITY`; placeholders now stop startup
  with a clear message instead of a confusing login failure.
- README documented `MAX_INPUT_TOKENS` but the code read `MIMICBOT_MAX_INPUT_TOKENS`
  (both work now).

### Faster & cheaper

- System prompt ~6.3k → ~1.7k tokens (name-only tool index; schemas carry descriptions).
- Keyword selection attaches specific tools, not whole categories (e.g. "lock general"
  44 → 26 schemas, "make a role menu" 70 → 41).
- Context: duplicate history removed, internal settings hidden, budget-trimmed,
  default input cap 200k → 48k tokens, smaller tool-result caps, `prev` bookkeeping
  stripped from tool results.
- Read-only tools in one round run in parallel; read-only calls skip the audit log.
- Channel-overwrite batches run in parallel (Discord rate-limits per channel).
- Startup no longer blocks on member chunking; DB has retention pruning + new indexes.
- Optional `OPENROUTER_REASONING_EFFORT` for thinking models.

### New features (29 new tools, 314 total)

- **Server logging** — `set_log_channel` (deleted/edited messages, joins/leaves, bans,
  role/nick changes, channel/role edits, voice).
- **Auto-responders** — keyword replies with no AI cost (`add_auto_response`, …).
- **Automatic anti-raid** — join-rate detection + new-account handling (`set_antiraid`).
- **Verification gate** — verify button + unverified role (`setup_verification`).
- **Warning escalation** — `set_warning_policy` ("3:timeout:1h, 5:kick"), `warn_member dm=true`.
- **Button / dropdown role menus** that survive restarts (`create_button_role_menu`).
- **Channel automation** — auto-thread, auto-publish, media-only, block links.
- **Stat counter channels** — `create_stats_channel` (members, humans, bots, boosts…).
- **Sticky messages that stay at the bottom** — `pin_sticky repost=true`.
- **Purge filters** — by user, bots only, text, links, attachments (pins are kept).
- `nuke_channel`, `sort_channels`, `clear_reactions`, `export_members` (CSV),
  `export_channel_transcript`, `get_member_avatar`, `get_role_info`,
  `list_undoable_actions`, ticket transcripts on close, recurring posts with a start
  time ("every Monday 9am"), AutoMod timeout actions, banning users who already left.

### Project layout

The flat package was split into domain packages (`core/`, `bot/`, `ai/`, `storage/`,
`slash/`, `utils/`, `tools/<domain>/`), with a test suite (`tests/`, 394 tests) and
`pyproject.toml` (ruff + pytest config).
