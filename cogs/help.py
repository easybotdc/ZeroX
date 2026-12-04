import discord
from discord.ext import bridge, commands

from database import get_db
from utils.permissions import get_user_tier, TIER_MEMBER, TIER_MOD, TIER_ADMIN, TIER_CONTROLLER
from utils.helpers import live_prefix, with_prefix
from zeroai.core.access import is_admin_or_owner


def _help_respond(ctx, *args, **kwargs):
    is_app = bool(getattr(ctx, "is_app", False) or getattr(ctx, "interaction", None))
    if not is_app:
        kwargs.pop("ephemeral", None)
    return ctx.respond(*args, **kwargs)

db = get_db()

COMMANDS_METADATA = {
    "Moderation": [
        {"name": "report", "syntax": "!report @user reason", "example": "!report alex harassment", "desc": "Reports a member to staff.", "tier": TIER_MEMBER},
        {"name": "kick", "syntax": "!kick @user [reason]", "example": "!kick alex being rude", "desc": "Kicks a member.", "tier": TIER_MOD},
        {"name": "mute", "syntax": "!mute @user [10m] [reason]", "example": "!mute alex 2 hours spam", "desc": "Mutes a member (no 28-day cap). Defaults to 10 minutes.", "tier": TIER_MOD},
        {"name": "unmute", "syntax": "!unmute @user", "example": "!unmute alex", "desc": "Unmutes a member.", "tier": TIER_MOD},
        {"name": "timeout", "syntax": "!timeout @user [10m] [reason]", "example": "!timeout alex 10 minutes spam", "desc": "Times out a member (max 28d). Defaults to 10 minutes.", "tier": TIER_MOD},
        {"name": "untimeout", "syntax": "!untimeout @user", "example": "!untimeout alex", "desc": "Removes a timeout.", "tier": TIER_MOD},
        {"name": "warn", "syntax": "!warn @user [reason]", "example": "!warn alex spam", "desc": "Warns a member.", "tier": TIER_MOD},
        {"name": "warnings", "syntax": "!warnings @user", "example": "!warnings alex", "desc": "Lists a member's warnings.", "tier": TIER_MOD},
        {"name": "unwarn", "syntax": "!unwarn 3", "example": "!unwarn 3", "desc": "Deletes one warning by ID.", "tier": TIER_MOD},
        {"name": "clearwarnings", "syntax": "!clearwarnings @user", "example": "!clearwarnings alex", "desc": "Clears a member's warnings.", "tier": TIER_ADMIN},
        {"name": "reports", "syntax": "!reports", "desc": "Lists open reports.", "tier": TIER_MOD},
        {"name": "resolvereport", "syntax": "!resolvereport 3", "example": "!resolvereport 3", "desc": "Closes a report.", "tier": TIER_MOD},
        {"name": "slowmode", "syntax": "!slowmode 10s", "example": "!slowmode off", "desc": "Sets or disables slowmode.", "tier": TIER_MOD},
        {"name": "purge", "syntax": "!purge [10]", "example": "!purge 25", "desc": "Deletes recent, non-pinned messages.", "tier": TIER_MOD},
        {"name": "cleanup", "syntax": "!cleanup [20]", "example": "!cleanup 15", "desc": "Deletes recent bot messages.", "tier": TIER_MOD},
        {"name": "lock", "syntax": "!lock [#channel]", "desc": "Locks a channel.", "tier": TIER_MOD},
        {"name": "unlock", "syntax": "!unlock [#channel]", "desc": "Unlocks a channel.", "tier": TIER_MOD},
        {"name": "nick", "syntax": "!nick @user [name]", "example": "!nick alex reset", "desc": "Sets or clears a nickname.", "tier": TIER_MOD},
        {"name": "pin", "syntax": "!pin", "desc": "Pins a message (reply to it, or give an ID).", "tier": TIER_MOD},
        {"name": "unpin", "syntax": "!unpin", "desc": "Unpins a message (reply to it, or give an ID).", "tier": TIER_MOD},
        {"name": "hide", "syntax": "!hide [#channel]", "desc": "Hides a channel from @everyone.", "tier": TIER_MOD},
        {"name": "unhide", "syntax": "!unhide [#channel]", "desc": "Unhides a channel.", "tier": TIER_MOD},
        {"name": "snipe", "syntax": "!snipe", "desc": "Shows the last deleted message here.", "tier": TIER_MOD},
        {"name": "editsnipe", "syntax": "!editsnipe", "desc": "Shows the last edited message here.", "tier": TIER_MOD},
        {"name": "topic", "syntax": "!topic text", "example": "!topic Read the rules first.", "desc": "Sets this channel's topic.", "tier": TIER_MOD},
        {"name": "voicekick", "syntax": "!voicekick @user", "example": "!voicekick alex", "desc": "Disconnects a member from voice.", "tier": TIER_MOD},
        {"name": "voicemute", "syntax": "!voicemute @user", "example": "!voicemute alex", "desc": "Server-mutes a member in voice.", "tier": TIER_MOD},
        {"name": "voiceunmute", "syntax": "!voiceunmute @user", "example": "!voiceunmute alex", "desc": "Removes a server voice mute.", "tier": TIER_MOD},
        {"name": "deafen", "syntax": "!deafen @user", "example": "!deafen alex", "desc": "Server-deafens a member in voice.", "tier": TIER_MOD},
        {"name": "undeafen", "syntax": "!undeafen @user", "example": "!undeafen alex", "desc": "Removes a server deafen.", "tier": TIER_MOD},
        {"name": "move", "syntax": "!move @user #voice", "example": "!move alex Music", "desc": "Moves a member to another voice channel.", "tier": TIER_MOD},
        {"name": "ban", "syntax": "!ban @user [reason]", "example": "!ban alex raid", "desc": "Bans a member.", "tier": TIER_ADMIN},
        {"name": "softban", "syntax": "!softban @user [reason]", "example": "!softban alex raid", "desc": "Bans then unbans to wipe recent messages.", "tier": TIER_ADMIN},
        {"name": "idban", "syntax": "!idban 123456789 [reason]", "example": "!idban 123456789 raid", "desc": "Bans a user by Discord ID.", "tier": TIER_ADMIN},
        {"name": "unban", "syntax": "!unban name or id", "example": "!unban alex", "desc": "Unbans a user.", "tier": TIER_ADMIN},
    ],
    "Administration": [
        {"name": "setup", "syntax": "!setup", "desc": "Creates Bot Mod / Admin / Controller roles.", "tier": TIER_CONTROLLER},
        {"name": "setreportchannel", "syntax": "!setreportchannel #channel", "example": "!setreportchannel #staff-logs", "desc": "Sets where reports are posted.", "tier": TIER_CONTROLLER},
        {"name": "setmodlog", "syntax": "!setmodlog #channel", "example": "!setmodlog #staff-logs", "desc": "Sets where mod actions are logged.", "tier": TIER_CONTROLLER},
        {"name": "automod", "syntax": "!automod [on|off]", "example": "!automod on", "desc": "Views or edits the word filter.", "tier": TIER_ADMIN},
        {"name": "blockedwords", "syntax": "!blockedwords", "desc": "Lists blocked words.", "tier": TIER_ADMIN},
        {"name": "addblocked", "syntax": "!addblocked word", "example": "!addblocked spamword", "desc": "Adds a blocked word.", "tier": TIER_ADMIN},
        {"name": "delblocked", "syntax": "!delblocked word", "example": "!delblocked spamword", "desc": "Removes a blocked word.", "tier": TIER_ADMIN},
        {"name": "ignorechannel", "syntax": "!ignorechannel [#channel]", "example": "!ignorechannel #memes", "desc": "Toggles automod ignore for a channel.", "tier": TIER_ADMIN},
        {"name": "setmemberrole", "syntax": "!setmemberrole @Role", "example": "!setmemberrole none", "desc": "Restricts bot access to a role.", "tier": TIER_CONTROLLER},
        {"name": "addchannel", "syntax": "!addchannel [type] name", "example": "!addchannel voice Music", "desc": "Creates a channel. Type defaults to text.", "tier": TIER_CONTROLLER},
        {"name": "delchannel", "syntax": "!delchannel #channel", "desc": "Deletes a channel.", "tier": TIER_CONTROLLER},
        {"name": "addcategory", "syntax": "!addcategory name", "desc": "Creates a category.", "tier": TIER_CONTROLLER},
        {"name": "delcategory", "syntax": "!delcategory name", "desc": "Deletes a category.", "tier": TIER_CONTROLLER},
        {"name": "addrole", "syntax": "!addrole name [color]", "example": "!addrole Event Staff red", "desc": "Creates a role. Optional color and `perms: kick, ban`.", "tier": TIER_CONTROLLER},
        {"name": "delrole", "syntax": "!delrole @Role", "example": "!delrole Event Staff", "desc": "Deletes a role.", "tier": TIER_CONTROLLER},
        {"name": "assignrole", "syntax": "!assignrole @user @Role", "example": "!assignrole alex Bot Mod", "desc": "Gives a role.", "tier": TIER_CONTROLLER},
        {"name": "removerole", "syntax": "!removerole @user @Role", "example": "!removerole alex Bot Mod", "desc": "Removes a role.", "tier": TIER_CONTROLLER},
        {"name": "createevent", "syntax": "!createevent name 2h location", "example": "!createevent Movie Night 2h Discord", "desc": "Creates a scheduled event.", "tier": TIER_CONTROLLER},
        {"name": "renamechannel", "syntax": "!renamechannel #channel new-name", "desc": "Renames a channel.", "tier": TIER_CONTROLLER},
        {"name": "say", "syntax": "!say text", "desc": "Makes the bot say something.", "tier": TIER_CONTROLLER},
        {"name": "embed", "syntax": "!embed title | body", "example": "!embed Rules | Be kind.", "desc": "Sends a simple embed.", "tier": TIER_CONTROLLER},
        {"name": "lockdown", "syntax": "!lockdown", "desc": "Locks every unlocked text channel.", "tier": TIER_ADMIN},
        {"name": "unlockdown", "syntax": "!unlockdown", "desc": "Reverses the last lockdown.", "tier": TIER_ADMIN},
        {"name": "createinvite", "syntax": "!createinvite [1d]", "example": "!createinvite 1h", "desc": "Creates an invite for this channel.", "tier": TIER_ADMIN},
        {"name": "invites", "syntax": "!invites", "desc": "Lists this server's invites.", "tier": TIER_ADMIN},
        {"name": "addemoji", "syntax": "!addemoji :emoji:", "example": "!addemoji blob url", "desc": "Adds a custom emoji.", "tier": TIER_ADMIN},
        {"name": "delemoji", "syntax": "!delemoji name", "example": "!delemoji blob", "desc": "Deletes a custom emoji.", "tier": TIER_ADMIN},
        {"name": "autorole", "syntax": "!autorole @Role", "example": "!autorole none", "desc": "Sets the role given to new members.", "tier": TIER_CONTROLLER},
        {"name": "welcome", "syntax": "!welcome #channel [message]", "example": "!welcome #general Welcome {user}!", "desc": "Automatic welcome messages for new members (no AI). `{user}` `{server}` `{count}`; `!welcome off` stops them.", "tier": TIER_ADMIN},
    ],
    "Games": [
        {"name": "trivia", "syntax": "!trivia", "desc": "Starts a trivia question.", "tier": TIER_MEMBER},
        {"name": "tictactoe", "syntax": "!tictactoe @user", "example": "!tictactoe alex", "desc": "Play Tic-Tac-Toe.", "tier": TIER_MEMBER},
        {"name": "rps", "syntax": "!rps rock", "example": "!rps s", "desc": "Rock-paper-scissors. Also `r` / `p` / `s`.", "tier": TIER_MEMBER},
        {"name": "8ball", "syntax": "!8ball question", "example": "!8ball will it rain?", "desc": "Ask the magic 8-ball.", "tier": TIER_MEMBER},
        {"name": "choose", "syntax": "!choose pizza tacos", "example": "!choose pizza or tacos", "desc": "Picks one option. Commas, `or`, or spaces.", "tier": TIER_MEMBER},
        {"name": "hangman", "syntax": "!hangman [letter]", "example": "!hangman e", "desc": "Starts hangman, or guesses a letter.", "tier": TIER_MEMBER},
        {"name": "connect4", "syntax": "!connect4 @user", "example": "!connect4 alex", "desc": "Play Connect 4.", "tier": TIER_MEMBER},
        {"name": "minesweeper", "syntax": "!minesweeper", "desc": "Sends a spoiler minesweeper grid.", "tier": TIER_MEMBER},
        {"name": "guess", "syntax": "!guess [number]", "example": "!guess 50", "desc": "Guess a number from 1 to 100.", "tier": TIER_MEMBER},
        {"name": "wyr", "syntax": "!wyr", "desc": "Asks a would-you-rather question.", "tier": TIER_MEMBER},
    ],
    "Utility": [
        {"name": "help", "syntax": "!help [command]", "example": "!help timeout", "desc": "Browse unique commands, or look one up.", "tier": TIER_MEMBER},
        {"name": "aliases", "syntax": "!aliases [name]", "example": "!aliases timeout", "desc": "Lists aliases, or looks one up.", "tier": TIER_MEMBER},
        {"name": "ping", "syntax": "!ping", "desc": "Checks the bot's latency.", "tier": TIER_MEMBER},
        {"name": "uptime", "syntax": "!uptime", "desc": "Shows how long the bot has been running.", "tier": TIER_MEMBER},
        {"name": "about", "syntax": "!about", "desc": "About the ZeroX bot.", "tier": TIER_MEMBER},
        {"name": "rank", "syntax": "!rank", "desc": "Shows your ZeroX access tier.", "tier": TIER_MEMBER},
        {"name": "invite", "syntax": "!invite", "desc": "Creates an invite link for ZeroX.", "tier": TIER_MEMBER},
        {"name": "prefix", "syntax": "!prefix", "desc": "Shows the current command prefix.", "tier": TIER_MEMBER},
        {"name": "poll", "syntax": "!poll question", "example": "!poll Pizza? | Yes | No", "desc": "Yes/no poll, or add options with `|`.", "tier": TIER_MEMBER},
        {"name": "membercount", "syntax": "!membercount", "desc": "Shows the server's member count.", "tier": TIER_MEMBER},
        {"name": "avatar", "syntax": "!avatar [member]", "desc": "Shows a member's avatar.", "tier": TIER_MEMBER},
        {"name": "roleinfo", "syntax": "!roleinfo <role>", "desc": "Shows details about a role.", "tier": TIER_MEMBER},
        {"name": "roles", "syntax": "!roles", "desc": "Lists this server's roles.", "tier": TIER_MEMBER},
        {"name": "inrole", "syntax": "!inrole @Role", "example": "!inrole Bot Mod", "desc": "Lists members who have a role.", "tier": TIER_MEMBER},
        {"name": "serverinfo", "syntax": "!serverinfo", "desc": "Displays detailed server specifications.", "tier": TIER_MEMBER},
        {"name": "userinfo", "syntax": "!userinfo [member]", "desc": "Displays detailed statistics for a user.", "tier": TIER_MEMBER},
        {"name": "joined", "syntax": "!joined [member]", "example": "!joined alex", "desc": "Shows when a member joined.", "tier": TIER_MEMBER},
        {"name": "banner", "syntax": "!banner [member]", "desc": "Shows a member's profile banner.", "tier": TIER_MEMBER},
        {"name": "serverbanner", "syntax": "!serverbanner", "desc": "Shows the server banner.", "tier": TIER_MEMBER},
        {"name": "channelinfo", "syntax": "!channelinfo [channel]", "desc": "Shows details about a channel.", "tier": TIER_MEMBER},
        {"name": "id", "syntax": "!id [user|role|channel]", "desc": "Shows the Discord ID of a target.", "tier": TIER_MEMBER},
        {"name": "snowflake", "syntax": "!snowflake 123456789", "example": "!snowflake 123456789012345678", "desc": "Shows when a Discord ID was created.", "tier": TIER_MEMBER},
        {"name": "servericon", "syntax": "!servericon", "desc": "Shows the server icon.", "tier": TIER_MEMBER},
        {"name": "emojis", "syntax": "!emojis", "desc": "Lists custom server emojis.", "tier": TIER_MEMBER},
        {"name": "enlarge", "syntax": "!enlarge :emoji:", "example": "!enlarge :blob:", "desc": "Shows a large version of a custom emoji.", "tier": TIER_MEMBER},
        {"name": "perms", "syntax": "!perms [member]", "example": "!perms alex", "desc": "Shows a member's permissions here.", "tier": TIER_MEMBER},
        {"name": "boosters", "syntax": "!boosters", "desc": "Lists current server boosters.", "tier": TIER_MEMBER},
        {"name": "oldest", "syntax": "!oldest", "desc": "Shows the longest-standing members.", "tier": TIER_MEMBER},
        {"name": "youngest", "syntax": "!youngest", "desc": "Shows the newest members.", "tier": TIER_MEMBER},
        {"name": "firstmessage", "syntax": "!firstmessage [#channel]", "desc": "Jumps to the first message in a channel.", "tier": TIER_MEMBER},
        {"name": "remind", "syntax": "!remind 10m text", "example": "!remind 10 minutes stretch", "desc": "Reminds you later.", "tier": TIER_MEMBER},
        {"name": "color", "syntax": "!color red", "example": "!color #5865F2", "desc": "Shows a color from a name or hex code.", "tier": TIER_MEMBER},
        {"name": "calc", "syntax": "!calc 2+2*3", "example": "!calc (10+5)/3", "desc": "Evaluates a simple math expression.", "tier": TIER_MEMBER},
        {"name": "timestamp", "syntax": "!timestamp 2h", "example": "!timestamp now", "desc": "Builds a Discord timestamp.", "tier": TIER_MEMBER},
        {"name": "encode", "syntax": "!encode base64 text", "example": "!encode base64 hello", "desc": "Encodes text as base64, hex, or rot13.", "tier": TIER_MEMBER},
        {"name": "decode", "syntax": "!decode base64 text", "example": "!decode base64 aGVsbG8=", "desc": "Decodes text from base64, hex, or rot13.", "tier": TIER_MEMBER},
    ],
    "Fun": [
        {"name": "coinflip", "syntax": "!coinflip", "desc": "Flips a coin.", "tier": TIER_MEMBER},
        {"name": "roll", "syntax": "!roll [2d6]", "example": "!roll 20", "desc": "Rolls dice. `2d6`, `d20`, or just `20`.", "tier": TIER_MEMBER},
        {"name": "joke", "syntax": "!joke", "desc": "Tells a random safe joke.", "tier": TIER_MEMBER},
        {"name": "meme", "syntax": "!meme", "desc": "Fetches a random meme from Reddit.", "tier": TIER_MEMBER},
        {"name": "rate", "syntax": "!rate <anything>", "desc": "Rates anything from 0 to 100.", "tier": TIER_MEMBER},
        {"name": "ship", "syntax": "!ship <member> [member]", "desc": "Calculates a compatibility score.", "tier": TIER_MEMBER},
        {"name": "hug", "syntax": "!hug <member>", "desc": "Gives another member a friendly hug.", "tier": TIER_MEMBER},
        {"name": "pat", "syntax": "!pat <member>", "desc": "Gives another member a pat.", "tier": TIER_MEMBER},
        {"name": "slap", "syntax": "!slap <member>", "desc": "Slaps another member (playfully).", "tier": TIER_MEMBER},
        {"name": "kiss", "syntax": "!kiss <member>", "desc": "Sends a friendly kiss.", "tier": TIER_MEMBER},
        {"name": "poke", "syntax": "!poke <member>", "desc": "Pokes another member.", "tier": TIER_MEMBER},
        {"name": "highfive", "syntax": "!highfive <member>", "desc": "High-fives another member.", "tier": TIER_MEMBER},
        {"name": "wave", "syntax": "!wave <member>", "desc": "Waves at another member.", "tier": TIER_MEMBER},
        {"name": "cookie", "syntax": "!cookie <member>", "desc": "Gives someone a cookie.", "tier": TIER_MEMBER},
        {"name": "compliment", "syntax": "!compliment [member]", "desc": "Gives a random compliment.", "tier": TIER_MEMBER},
        {"name": "slots", "syntax": "!slots", "desc": "Spins a tiny slot machine.", "tier": TIER_MEMBER},
        {"name": "reverse", "syntax": "!reverse <text>", "desc": "Reverses your text.", "tier": TIER_MEMBER},
        {"name": "clap", "syntax": "!clap <text>", "desc": "Puts clap emojis between words.", "tier": TIER_MEMBER},
        {"name": "emojify", "syntax": "!emojify text", "example": "!emojify hello", "desc": "Turns letters into regional-indicator emojis.", "tier": TIER_MEMBER},
        {"name": "mock", "syntax": "!mock text", "example": "!mock I am very serious", "desc": "Writes text in sPonGeBoB cAsE.", "tier": TIER_MEMBER},
        {"name": "owo", "syntax": "!owo text", "example": "!owo hello there", "desc": "OwO-ifies your text.", "tier": TIER_MEMBER},
        {"name": "cat", "syntax": "!cat", "desc": "Sends a random cat picture.", "tier": TIER_MEMBER},
        {"name": "dog", "syntax": "!dog", "desc": "Sends a random dog picture.", "tier": TIER_MEMBER},
        {"name": "fox", "syntax": "!fox", "desc": "Sends a random fox picture.", "tier": TIER_MEMBER},
        {"name": "duck", "syntax": "!duck", "desc": "Sends a random duck picture.", "tier": TIER_MEMBER},
        {"name": "fact", "syntax": "!fact", "desc": "Shares a random fun fact.", "tier": TIER_MEMBER},
        {"name": "quote", "syntax": "!quote", "desc": "Shares a short quote.", "tier": TIER_MEMBER},
        {"name": "advice", "syntax": "!advice", "desc": "Gives a short piece of advice.", "tier": TIER_MEMBER},
    ],
    "Arcade": [
        {"name": "typerace", "syntax": "!typerace", "desc": "Typing race: first to type the sentence wins (shows WPM).", "tier": TIER_MEMBER},
        {"name": "scramble", "syntax": "!scramble", "desc": "Unscramble the word before time runs out.", "tier": TIER_MEMBER},
        {"name": "reaction", "syntax": "!reaction", "desc": "Reaction test: first to click the button wins.", "tier": TIER_MEMBER},
        {"name": "blackjack", "syntax": "!blackjack", "desc": "Play blackjack against the dealer.", "tier": TIER_MEMBER},
        {"name": "fight", "syntax": "!fight @user", "example": "!fight alex", "desc": "Fun turn-based battle with another member.", "tier": TIER_MEMBER},
        {"name": "truth", "syntax": "!truth", "desc": "A random truth question.", "tier": TIER_MEMBER},
        {"name": "dare", "syntax": "!dare", "desc": "A random (safe) dare.", "tier": TIER_MEMBER},
        {"name": "nhie", "syntax": "!nhie", "desc": "Never have I ever… with ✅/❌ reactions.", "tier": TIER_MEMBER},
        {"name": "wordle", "syntax": "!wordle", "desc": "Guess the 5-letter word in 6 tries.", "tier": TIER_MEMBER},
        {"name": "higherlower", "syntax": "!higherlower", "desc": "Higher or lower? Build the longest streak.", "tier": TIER_MEMBER},
        {"name": "mathrace", "syntax": "!mathrace", "desc": "Math race: first to solve the sum wins.", "tier": TIER_MEMBER},
        {"name": "level", "syntax": "!level [member]", "example": "!level alex", "desc": "Shows a level, XP and progress bar (when levels are on).", "tier": TIER_MEMBER},
        {"name": "levels", "syntax": "!levels", "desc": "Top 10 members by level and XP.", "tier": TIER_MEMBER},
    ],
    "Lookup": [
        {"name": "weather", "syntax": "!weather city", "example": "!weather Rome", "desc": "Current weather for a city.", "tier": TIER_MEMBER},
        {"name": "define", "syntax": "!define word", "example": "!define serendipity", "desc": "Dictionary definition of an English word.", "tier": TIER_MEMBER},
        {"name": "wiki", "syntax": "!wiki topic", "example": "!wiki black hole", "desc": "Wikipedia summary of a topic.", "tier": TIER_MEMBER},
        {"name": "pokemon", "syntax": "!pokemon name", "example": "!pokemon pikachu", "desc": "Pokédex entry with stats.", "tier": TIER_MEMBER},
        {"name": "qr", "syntax": "!qr text", "example": "!qr https://discord.com", "desc": "Turns text or a link into a QR code.", "tier": TIER_MEMBER},
        {"name": "upsidedown", "syntax": "!upsidedown text", "example": "!upsidedown hello", "desc": "Writes your text upside down.", "tier": TIER_MEMBER},
        {"name": "github", "syntax": "!github user or user/repo", "example": "!github torvalds/linux", "desc": "GitHub profile or repository info.", "tier": TIER_MEMBER},
        {"name": "countdown", "syntax": "!countdown [seconds]", "example": "!countdown 10", "desc": "Live countdown (max 30s).", "tier": TIER_MEMBER},
    ],
    "Economy": [
        {"name": "balance", "syntax": "!balance [member]", "desc": "Shows wallet, bank and total coins.", "tier": TIER_MEMBER},
        {"name": "daily", "syntax": "!daily", "desc": "Daily coins; claiming every day builds a streak bonus.", "tier": TIER_MEMBER},
        {"name": "weekly", "syntax": "!weekly", "desc": "Weekly coins.", "tier": TIER_MEMBER},
        {"name": "work", "syntax": "!work", "desc": "Work a random job for coins (once an hour).", "tier": TIER_MEMBER},
        {"name": "pay", "syntax": "!pay @user amount", "example": "!pay alex 250", "desc": "Send coins to someone. Amounts like 500, 1.5k or all.", "tier": TIER_MEMBER},
        {"name": "deposit", "syntax": "!deposit [amount|all]", "desc": "Move coins to the bank, where robbers can't reach them.", "tier": TIER_MEMBER},
        {"name": "withdraw", "syntax": "!withdraw [amount|all]", "desc": "Move coins from the bank to your wallet.", "tier": TIER_MEMBER},
        {"name": "rob", "syntax": "!rob @user", "example": "!rob alex", "desc": "Try to rob a wallet (40% chance; get caught and you pay a fine).", "tier": TIER_MEMBER},
        {"name": "gamble", "syntax": "!gamble amount", "example": "!gamble 100", "desc": "Coin-flip bet: 45% chance to double it.", "tier": TIER_MEMBER},
        {"name": "richest", "syntax": "!richest", "desc": "Top 10 richest members.", "tier": TIER_MEMBER},
        {"name": "shop", "syntax": "!shop", "desc": "Browse the server shop.", "tier": TIER_MEMBER},
        {"name": "buy", "syntax": "!buy item", "example": "!buy VIP", "desc": "Buy a shop item (some give a role).", "tier": TIER_MEMBER},
        {"name": "inventory", "syntax": "!inventory [member]", "desc": "Items you've bought.", "tier": TIER_MEMBER},
        {"name": "shopadd", "syntax": "!shopadd price | name | [@role] | [description]", "example": "!shopadd 5000 | VIP | @VIP | Gold name", "desc": "Adds a shop item, optionally selling a role.", "tier": TIER_ADMIN},
        {"name": "shopremove", "syntax": "!shopremove id", "example": "!shopremove 3", "desc": "Removes a shop item.", "tier": TIER_ADMIN},
        {"name": "givecoins", "syntax": "!givecoins @user amount", "example": "!givecoins alex 1000", "desc": "Gives coins (or takes them with a minus).", "tier": TIER_ADMIN},
    ],
    "Levels": [
        {"name": "levelsystem", "syntax": "!levelsystem [on|off]", "desc": "Turns levels on/off, or shows the setup.", "tier": TIER_ADMIN},
        {"name": "levelchannel", "syntax": "!levelchannel #channel|here|dm|off", "example": "!levelchannel #level-ups", "desc": "Where level-ups are announced.", "tier": TIER_ADMIN},
        {"name": "levelmessage", "syntax": "!levelmessage text", "example": "!levelmessage GG {mention}, you hit level {level}!", "desc": "Level-up message. {mention} {user} {level} {server}.", "tier": TIER_ADMIN},
        {"name": "levelrole", "syntax": "!levelrole level @role|remove", "example": "!levelrole 10 @Active", "desc": "Role reward at a level.", "tier": TIER_ADMIN},
        {"name": "levelroles", "syntax": "!levelroles", "desc": "Lists level role rewards.", "tier": TIER_ADMIN},
        {"name": "levelstack", "syntax": "!levelstack on|off", "desc": "Keep every level role, or only the highest.", "tier": TIER_ADMIN},
        {"name": "xprate", "syntax": "!xprate xp [cooldown]", "example": "!xprate 25 60", "desc": "XP per message and cooldown in seconds.", "tier": TIER_ADMIN},
        {"name": "noxp", "syntax": "!noxp #channel|@role", "example": "!noxp #bots", "desc": "Toggles no-XP for a channel or role.", "tier": TIER_ADMIN},
        {"name": "xpboost", "syntax": "!xpboost @role|#channel multiplier", "example": "!xpboost @Booster 2", "desc": "XP booster (2 = double, 1 = remove).", "tier": TIER_ADMIN},
        {"name": "xpboosts", "syntax": "!xpboosts", "desc": "Lists XP boosters and no-XP channels/roles.", "tier": TIER_ADMIN},
        {"name": "givexp", "syntax": "!givexp @user amount", "example": "!givexp alex 500", "desc": "Gives (or with a minus, takes) XP.", "tier": TIER_ADMIN},
        {"name": "setlevel", "syntax": "!setlevel @user level", "example": "!setlevel alex 10", "desc": "Sets a member's level.", "tier": TIER_ADMIN},
        {"name": "resetxp", "syntax": "!resetxp @user | all confirm", "desc": "Resets XP for one member or everyone.", "tier": TIER_ADMIN},
    ],
    "Applications": [
        {"name": "applications", "syntax": "!applications", "desc": "Lists applications you can apply for.", "tier": TIER_MEMBER},
        {"name": "apply", "syntax": "!apply name", "example": "!apply Staff", "desc": "Apply for something (answers go in your DMs).", "tier": TIER_MEMBER},
        {"name": "appcreate", "syntax": "!appcreate name", "example": "!appcreate Staff", "desc": "Creates an application form.", "tier": TIER_ADMIN},
        {"name": "appq", "syntax": "!appq name add|remove|list [text]", "example": "!appq Staff add Why do you want to join?", "desc": "Adds, removes or lists questions.", "tier": TIER_ADMIN},
        {"name": "appchannel", "syntax": "!appchannel name #channel", "example": "!appchannel Staff #applications", "desc": "Where staff review submissions.", "tier": TIER_ADMIN},
        {"name": "approle", "syntax": "!approle name @role|none", "example": "!approle Staff @Trial Mod", "desc": "Role given on accept.", "tier": TIER_ADMIN},
        {"name": "apppanel", "syntax": "!apppanel name [#channel]", "example": "!apppanel Staff #apply-here", "desc": "Posts an Apply button.", "tier": TIER_ADMIN},
        {"name": "appopen", "syntax": "!appopen name", "desc": "Opens an application.", "tier": TIER_ADMIN},
        {"name": "appclose", "syntax": "!appclose name", "desc": "Closes an application.", "tier": TIER_ADMIN},
        {"name": "appinfo", "syntax": "!appinfo name", "desc": "Shows an application's setup.", "tier": TIER_ADMIN},
        {"name": "appdelete", "syntax": "!appdelete name", "desc": "Deletes an application.", "tier": TIER_ADMIN},
    ],
    "Community": [
        {"name": "birthday", "syntax": "!birthday set|remove [date]", "example": "!birthday set Dec 25", "desc": "Save your birthday for a shout-out.", "tier": TIER_MEMBER},
        {"name": "birthdays", "syntax": "!birthdays [month]", "desc": "Lists birthdays.", "tier": TIER_MEMBER},
        {"name": "inviteboard", "syntax": "!inviteboard", "desc": "Top inviters (when invite tracking is on).", "tier": TIER_MEMBER},
        {"name": "birthdaychannel", "syntax": "!birthdaychannel #channel|off", "desc": "Where birthday wishes go.", "tier": TIER_ADMIN},
        {"name": "starboard", "syntax": "!starboard #channel [min] [emoji] | off", "example": "!starboard #hall-of-fame 3", "desc": "Starboard for popular messages.", "tier": TIER_ADMIN},
        {"name": "tempvc", "syntax": "!tempvc <hub voice> [category] | off", "example": "!tempvc Join to Create", "desc": "Join-to-create voice rooms.", "tier": TIER_ADMIN},
        {"name": "ticketpanel", "syntax": "!ticketpanel [#channel] [@staff]", "example": "!ticketpanel #support @Staff", "desc": "Posts an Open-ticket button.", "tier": TIER_ADMIN},
        {"name": "rolemenu", "syntax": "!rolemenu @role @role …", "example": "!rolemenu @Gamer @Artist", "desc": "Self-assign role buttons.", "tier": TIER_ADMIN},
        {"name": "verification", "syntax": "!verification #channel @role | off", "example": "!verification #verify @Verified", "desc": "Verify button gate.", "tier": TIER_ADMIN},
        {"name": "logs", "syntax": "!logs #channel | off", "example": "!logs #server-logs", "desc": "Server logs: deletes, edits, joins, bans, roles.", "tier": TIER_ADMIN},
        {"name": "sticky", "syntax": "!sticky text | off", "desc": "Keeps a message at the bottom of this channel.", "tier": TIER_ADMIN},
        {"name": "autoreply", "syntax": "!autoreply add trigger | reply · remove id", "example": "!autoreply add ip | play.server.net", "desc": "Automatic replies to keywords.", "tier": TIER_ADMIN},
        {"name": "autoreplies", "syntax": "!autoreplies", "desc": "Lists auto-replies.", "tier": TIER_ADMIN},
        {"name": "antiraid", "syntax": "!antiraid on|off", "desc": "Automatic anti-raid alerts.", "tier": TIER_ADMIN},
        {"name": "modmail", "syntax": "!modmail #channel [@staff] | off", "example": "!modmail #modmail @Staff", "desc": "Members DM the bot to reach staff.", "tier": TIER_ADMIN},
        {"name": "statchannel", "syntax": "!statchannel members|humans|bots|boosts|roles|channels", "example": "!statchannel members", "desc": "Live counter channel.", "tier": TIER_ADMIN},
        {"name": "counting", "syntax": "!counting [on|off]", "desc": "Makes this channel a counting channel.", "tier": TIER_ADMIN},
        {"name": "invitetracking", "syntax": "!invitetracking on|off", "desc": "Tracks who invited whom.", "tier": TIER_ADMIN},
    ],
    "AI": [
        {
            "name": "ai",
            "syntax": "!ai <what you want done>",
            "example": "!ai check server stats",
            "desc": (
                "Talk to the ZeroX AI: it can manage channels, roles, moderation, polls, tickets, giveaways, "
                "automations, stats, images and more. Server owner, Discord Administrators and Bot Controllers only."
            ),
            "tier": TIER_CONTROLLER,
            "ai": True,
        },
        {
            "name": "aibudget",
            "syntax": "!aibudget [amount|off]",
            "example": "!aibudget 20",
            "desc": "Shows this month's AI spend, or sets/removes a monthly AI budget.",
            "tier": TIER_CONTROLLER,
            "ai": True,
        },
        {"name": "translate", "syntax": "!translate [language] text", "example": "!translate italian good morning", "desc": "AI translation; reply to a message to translate it. Also right-click a message → Apps → Translate (AI).", "tier": TIER_CONTROLLER, "ai": True},
        {"name": "tldr", "syntax": "!tldr [10-200]", "example": "!tldr 100", "desc": "AI summary of the last messages in this channel. Also right-click → Apps → TL;DR from here (AI).", "tier": TIER_CONTROLLER, "ai": True},
    ],
    "Safety": [
        {"name": "tempban", "syntax": "!tempban @user 7d [reason]", "example": "!tempban alex 3d raiding", "desc": "Bans a member for a while, then unbans them automatically. They get an Appeal button if appeals are on.", "tier": TIER_ADMIN},
        {"name": "modlogs", "syntax": "!modlogs @user|id", "example": "!modlogs alex", "desc": "A member's warnings, bans, kicks, timeouts and temp-ban in one list.", "tier": TIER_MOD},
        {"name": "filter", "syntax": "!filter [spam|caps|invites|links on/off · mentions N · allow domain]", "example": "!filter invites on", "desc": "Extra AutoMod: message bursts, mass mentions, caps, invite links, links (with allowed domains). Staff are never filtered.", "tier": TIER_ADMIN},
        {"name": "antinuke", "syntax": "!antinuke on|off [limit] · !antinuke whitelist @user", "example": "!antinuke on 3", "desc": "Stops mass channel/role deletes, bans and kicks: removes the culprit's dangerous roles (kicks rogue bots) and alerts the owner.", "tier": TIER_CONTROLLER},
        {"name": "captcha", "syntax": "!captcha #channel @role | off", "example": "!captcha #verify @Verified", "desc": "Picture-code verification: members solve a captcha to get the role.", "tier": TIER_ADMIN},
        {"name": "appeals", "syntax": "!appeals #channel | off", "example": "!appeals #ban-appeals", "desc": "Banned members get an Appeal button in DMs; staff accept or deny in this channel.", "tier": TIER_ADMIN},
    ],
    "Economy+": [
        {"name": "fish", "syntax": "!fish", "desc": "Go fishing for coins (needs a fishing rod, every 3 min).", "tier": TIER_MEMBER},
        {"name": "hunt", "syntax": "!hunt", "desc": "Go hunting for coins (needs a bow, every 3 min).", "tier": TIER_MEMBER},
        {"name": "crime", "syntax": "!crime", "desc": "Commit a crime: big payout or a fine (every 30 min).", "tier": TIER_MEMBER},
        {"name": "heist", "syntax": "!heist @user", "example": "!heist alex", "desc": "Rob a wallet with a crew; more crew, better odds (every 2h).", "tier": TIER_MEMBER},
        {"name": "casino", "syntax": "!casino coinflip|dice|roulette|slots …", "example": "!casino roulette red 500", "desc": "Casino games with bets: coinflip ×2, dice ×5, roulette up to ×36, slots up to ×10.", "tier": TIER_MEMBER},
        {"name": "lottery", "syntax": "!lottery · !lottery buy [n]", "example": "!lottery buy 5", "desc": "Daily lottery: 100 coins per ticket, one winner takes the pot.", "tier": TIER_MEMBER},
        {"name": "quests", "syntax": "!quests", "desc": "Today's 3 quests with coin rewards, plus a bonus for finishing all.", "tier": TIER_MEMBER},
        {"name": "itemshop", "syntax": "!itemshop", "desc": "Built-in items: fishing rod, bow, padlock, lucky clover, energy drink, mystery box, XP potion, pet food.", "tier": TIER_MEMBER},
        {"name": "buyitem", "syntax": "!buyitem name [qty]", "example": "!buyitem fishing rod", "desc": "Buys a built-in item.", "tier": TIER_MEMBER},
        {"name": "use", "syntax": "!use item", "example": "!use mystery box", "desc": "Uses an item (padlock, lucky clover, energy drink, mystery box, XP potion).", "tier": TIER_MEMBER},
        {"name": "bag", "syntax": "!bag [member]", "desc": "Your built-in items and active effects.", "tier": TIER_MEMBER},
        {"name": "giveitem", "syntax": "!giveitem @user item [qty]", "example": "!giveitem alex padlock", "desc": "Gives items to a member.", "tier": TIER_MEMBER},
        {"name": "trade", "syntax": "!trade @user qty item for price", "example": "!trade alex 2 padlock for 700", "desc": "Sells items to a member for coins; they confirm with a button.", "tier": TIER_MEMBER},
        {"name": "pet", "syntax": "!pet · adopt type name · feed · play · rename · release", "example": "!pet adopt dog Rex", "desc": "Adopt a pet; a fed pet boosts fish/hunt/crime earnings up to +30%.", "tier": TIER_MEMBER},
    ],
    "Engagement": [
        {"name": "rankcard", "syntax": "!rankcard [member]", "desc": "Your level as an image card.", "tier": TIER_MEMBER},
        {"name": "profile", "syntax": "!profile [member]", "desc": "Profile with bio, rep, level, coins, pet and local time.", "tier": TIER_MEMBER},
        {"name": "bio", "syntax": "!bio text | clear", "example": "!bio I love pizza", "desc": "Sets the bio on your profile.", "tier": TIER_MEMBER},
        {"name": "rep", "syntax": "!rep @user", "example": "!rep alex", "desc": "Gives a reputation point (once a day).", "tier": TIER_MEMBER},
        {"name": "top", "syntax": "!top [week|month|all] [messages|voice]", "example": "!top month voice", "desc": "Most active members by messages or voice minutes.", "tier": TIER_MEMBER},
        {"name": "serverstats", "syntax": "!serverstats", "desc": "Joins, leaves and messages over the last 7 days.", "tier": TIER_MEMBER},
        {"name": "timezone", "syntax": "!timezone set Europe/Rome | remove", "example": "!timezone set UTC+2", "desc": "Saves your timezone for events and profiles.", "tier": TIER_MEMBER},
        {"name": "time", "syntax": "!time [member]", "example": "!time alex", "desc": "A member's local time.", "tier": TIER_MEMBER},
        {"name": "events", "syntax": "!events · !rsvp create Title | when | text · !rsvp cancel id", "example": "!rsvp create Movie night | tomorrow 21:00 | Dune", "desc": "Events with Going/Maybe/Can't buttons; going members get pinged 15 min before. Creating needs Bot Admin.", "tier": TIER_MEMBER},
        {"name": "gstart", "syntax": "!gstart 1h 2 prize [| need @role] [| bonus @role]", "example": "!gstart 1d 1 Nitro | need @Level 10 | bonus @Booster", "desc": "Button giveaway with a required role and double entries for a bonus role.", "tier": TIER_ADMIN},
        {"name": "gend", "syntax": "!gend id", "example": "!gend 4", "desc": "Ends a button giveaway now.", "tier": TIER_ADMIN},
        {"name": "greroll", "syntax": "!greroll id [count]", "example": "!greroll 4", "desc": "New winners for an ended button giveaway.", "tier": TIER_ADMIN},
        {"name": "glist", "syntax": "!glist", "desc": "Running button giveaways.", "tier": TIER_MEMBER},
        {"name": "voicexp", "syntax": "!voicexp on|off [xp per minute]", "example": "!voicexp on 8", "desc": "XP for talking in voice (not alone, not deafened).", "tier": TIER_ADMIN},
        {"name": "welcomecard", "syntax": "!welcomecard on|off", "desc": "Adds an image card to the welcome message.", "tier": TIER_ADMIN},
    ],
    "Toolkit": [
        {"name": "ticket", "syntax": "!ticket close|claim|add @user|remove @user|rename name", "example": "!ticket add alex", "desc": "Ticket controls inside a ticket channel. Claim and rename are for staff.", "tier": TIER_MEMBER},
        {"name": "embedbuilder", "syntax": "!embedbuilder [#channel]", "example": "!embedbuilder #announcements", "desc": "Build an embed in a form and post it.", "tier": TIER_ADMIN},
        {"name": "convert", "syntax": "!convert amount from to", "example": "!convert 100 usd eur", "desc": "Converts units (km/mi, kg/lb, c/f, l/gal, mb/gb…) and currencies.", "tier": TIER_MEMBER},
        {"name": "timer", "syntax": "!timer 10m [label]", "example": "!timer 25m study", "desc": "A countdown that pings you when it ends (max 24h).", "tier": TIER_MEMBER},
        {"name": "backup", "syntax": "!backup create|list|info|load id confirm|delete", "example": "!backup create before-revamp", "desc": "Saves roles, channels and permissions; restores what's missing (never deletes).", "tier": TIER_CONTROLLER},
        {"name": "notify", "syntax": "!notify youtube|twitch|reddit|rss source #channel [text] · list · remove id", "example": "!notify youtube @MrBeast #videos", "desc": "New videos, live streams, Reddit posts or RSS items posted in a channel.", "tier": TIER_ADMIN},
        {"name": "language", "syntax": "!language en|it", "example": "!language it", "desc": "Language for help and command descriptions.", "tier": TIER_ADMIN},
    ],
    "Music": [
        {"name": "radios", "syntax": "!radios query", "example": "!radios lofi", "desc": "Searches internet radio stations.", "tier": TIER_MEMBER},
        {"name": "radio", "syntax": "!radio query|number", "example": "!radio lofi", "desc": "Plays a radio station in your voice channel.", "tier": TIER_MEMBER},
        {"name": "play", "syntax": "!play url", "example": "!play https://example.com/song.mp3", "desc": "Plays a direct audio link (no YouTube/Spotify).", "tier": TIER_MEMBER},
        {"name": "stop", "syntax": "!stop", "desc": "Stops the music and leaves voice.", "tier": TIER_MEMBER},
        {"name": "volume", "syntax": "!volume 0-150", "example": "!volume 40", "desc": "Music volume.", "tier": TIER_MEMBER},
        {"name": "np", "syntax": "!np", "desc": "What's playing now.", "tier": TIER_MEMBER},
    ],
    "Server": [
        {"name": "afk", "syntax": "!afk [message]", "example": "!afk grabbing food", "desc": "Marks you as AFK until you talk again.", "tier": TIER_MEMBER},
        {"name": "tag", "syntax": "!tag name", "example": "!tag rules", "desc": "Shows a saved server tag.", "tier": TIER_MEMBER},
        {"name": "tagcreate", "syntax": "!tagcreate name content", "example": "!tagcreate rules Be kind.", "desc": "Creates a server tag.", "tier": TIER_MEMBER},
        {"name": "tagdelete", "syntax": "!tagdelete name", "example": "!tagdelete rules", "desc": "Deletes a server tag.", "tier": TIER_MEMBER},
        {"name": "tags", "syntax": "!tags", "desc": "Lists saved server tags.", "tier": TIER_MEMBER},
        {"name": "suggest", "syntax": "!suggest idea", "example": "!suggest add a movie night", "desc": "Submits a server suggestion.", "tier": TIER_MEMBER},
        {"name": "suggestions", "syntax": "!suggestions", "desc": "Lists open server suggestions.", "tier": TIER_MOD},
        {"name": "approvesuggest", "syntax": "!approvesuggest 3", "example": "!approvesuggest 3", "desc": "Approves a suggestion.", "tier": TIER_ADMIN},
        {"name": "denysuggest", "syntax": "!denysuggest 3", "example": "!denysuggest 3", "desc": "Denies a suggestion.", "tier": TIER_ADMIN},
        {"name": "note", "syntax": "!note @user text", "example": "!note alex warned in #general", "desc": "Adds a staff note about a member.", "tier": TIER_MOD},
        {"name": "notes", "syntax": "!notes @user", "example": "!notes alex", "desc": "Lists staff notes for a member.", "tier": TIER_MOD},
        {"name": "delnote", "syntax": "!delnote 3", "example": "!delnote 3", "desc": "Deletes a staff note by ID.", "tier": TIER_MOD},
        {"name": "giveaway", "syntax": "!giveaway 1h [winners] prize", "example": "!giveaway 1h 1 Nitro", "desc": "Starts a reaction giveaway.", "tier": TIER_ADMIN},
        {"name": "endgiveaway", "syntax": "!endgiveaway 3", "example": "!endgiveaway 3", "desc": "Ends a giveaway early.", "tier": TIER_ADMIN},
        {"name": "reroll", "syntax": "!reroll 3", "example": "!reroll 3", "desc": "Picks new winners for an ended giveaway.", "tier": TIER_ADMIN},
    ],
}

TIER_LABELS = {
    TIER_MEMBER: "Bot Member",
    TIER_MOD: "Bot Mod",
    TIER_ADMIN: "Bot Admin",
    TIER_CONTROLLER: "Bot Controller",
}

CATEGORY_EMOJI = {
    "Moderation": "🛡️",
    "Administration": "⚙️",
    "Games": "🎮",
    "Utility": "📊",
    "Fun": "🎈",
    "Server": "🏷️",
    "AI": "🤖",
    "Levels": "⭐",
    "Applications": "📝",
    "Community": "🏘️",
    "Economy": "🪙",
    "Arcade": "🕹️",
    "Lookup": "🔎",
    "Safety": "🚨",
    "Economy+": "🎣",
    "Engagement": "🎉",
    "Toolkit": "🧰",
    "Music": "🎵",
}


def can_see(cmd: dict, member, user_tier: int) -> bool:
    """Rank check for help listings. AI commands also open up for owner / Discord Administrators."""
    if cmd["tier"] <= user_tier:
        return True
    return bool(cmd.get("ai")) and isinstance(member, discord.Member) and is_admin_or_owner(member)


def find_command_meta(name: str):
    key = name.lower().lstrip("!/")
    for category, commands_list in COMMANDS_METADATA.items():
        for cmd in commands_list:
            if cmd["name"] == key:
                return category, cmd
    return None, None


_LOCALES: dict[str, dict] = {}


def guild_lang(guild_id: int | None) -> dict:
    """The help translation table for a server's `!language` (empty = English)."""
    if not guild_id:
        return {}
    try:
        from utils import feature_db

        code = feature_db.kv_get(guild_id, "lang", None)
    except Exception:  # noqa: BLE001 - help must work even if settings can't be read
        return {}
    if not code:
        return {}
    if code not in _LOCALES:
        import json
        from pathlib import Path

        try:
            _LOCALES[code] = json.loads((Path(__file__).resolve().parents[1] / "locales" / f"{code}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _LOCALES[code] = {}
    return _LOCALES[code]


def command_help_embed(meta: dict, category: str, prefix: str, guild_id: int | None = None) -> discord.Embed:
    loc = guild_lang(guild_id)
    lbl = loc.get("_labels", {})
    syntax = with_prefix(meta["syntax"], prefix)
    example = with_prefix(meta["example"], prefix) if meta.get("example") else syntax
    desc = with_prefix(loc.get(meta["name"], meta["desc"]), prefix)
    embed = discord.Embed(
        title=f"{prefix}{meta['name']}",
        description=desc,
        color=discord.Color.purple(),
    )
    embed.add_field(name=lbl.get("Usage", "Usage"), value=f"`{syntax}`", inline=False)
    embed.add_field(name=lbl.get("Example", "Example"), value=f"`{example}`", inline=False)
    embed.add_field(name=lbl.get("Rank", "Rank"), value=TIER_LABELS.get(meta["tier"], "Member"), inline=True)
    embed.add_field(name=lbl.get("Category", "Category"), value=category, inline=True)
    embed.set_footer(text=f"Names work too — you don't have to mention.  ·  {prefix}aliases for shortcuts")
    return embed


def _alias_map(bot) -> list[tuple[str, str]]:
    pairs = []
    for command in bot.commands:
        if getattr(command, "hidden", False):
            continue
        for alias in command.aliases or []:
            pairs.append((alias, command.name))
    pairs.sort(key=lambda item: (item[1], item[0]))
    return pairs


class HelpCategorySelect(discord.ui.Select):
    def __init__(self, user_tier: int, visible_categories: list, prefix: str):
        self.user_tier = user_tier
        self.prefix = prefix
        options = [
            discord.SelectOption(
                label=cat,
                description=f"View {cat} commands.",
                emoji=CATEGORY_EMOJI.get(cat, "📌"),
            )
            for cat in visible_categories
        ]
        super().__init__(
            placeholder="Select a category to browse...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        category = self.values[0]
        commands_list = COMMANDS_METADATA.get(category, [])
        accessible_commands = [
            cmd for cmd in commands_list if can_see(cmd, getattr(self.view, "user", None), self.user_tier)
        ]
        tier_badges = {
            TIER_MEMBER: "Member",
            TIER_MOD: "Mod",
            TIER_ADMIN: "Admin",
            TIER_CONTROLLER: "Controller",
        }
        loc = guild_lang(interaction.guild.id if interaction.guild else None)
        lines = []
        for cmd in accessible_commands:
            badge = tier_badges.get(cmd["tier"], "Member")
            syntax = with_prefix(cmd["syntax"], self.prefix)
            desc = with_prefix(loc.get(cmd["name"], cmd["desc"]), self.prefix)
            lines.append(f"`{syntax}` — {desc} *({badge}+)*")
        body = "\n".join(lines) or loc.get("_labels", {}).get("none", "No commands in this category for your rank.")
        if len(body) > 3900:
            body = body[:3899] + "…"
        embed = discord.Embed(
            title=f"{category} Commands",
            description=body,
            color=discord.Color.purple(),
        )
        embed.set_footer(text=f"ZeroX Help • {category} • {len(accessible_commands)} unique commands")
        await interaction.response.edit_message(embed=embed, view=self.view)


class HelpView(discord.ui.View):
    def __init__(self, user_tier: int, visible_categories: list, user: discord.Member, prefix: str):
        super().__init__(timeout=180.0)
        self.user = user
        self.prefix = prefix
        self.add_item(HelpCategorySelect(user_tier, visible_categories, prefix))

    def disable_all(self):
        for item in self.children:
            item.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user != self.user:
            await interaction.response.send_message(
                with_prefix("❌ This help menu belongs to someone else. Run `!help` to open your own.", self.prefix),
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self):
        self.disable_all()


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def _gate(self, ctx):
        if ctx.guild is None:
            return "❌ These commands can only be used in Discord servers."
        user_tier = get_user_tier(ctx.author)
        if user_tier == 0:
            custom_role_id = db.get_member_role(ctx.guild.id)
            role = ctx.guild.get_role(custom_role_id) if custom_role_id else None
            role_mention = role.mention if role else "the designated Member role"
            return f"❌ You do not have access to this bot. Requires {role_mention}."
        return None

    @bridge.bridge_command(
        name="help",
        aliases=["commands", "cmds"],
        description="Browse unique commands, or look one up: help timeout",
    )
    async def help(self, ctx, *, query: str = None):
        blocked = self._gate(ctx)
        if blocked:
            return await _help_respond(ctx, blocked, ephemeral=True)

        user_tier = get_user_tier(ctx.author)
        prefix = live_prefix(self.bot)
        if query:
            lookup = query.strip().split()[0].lstrip("!/")
            command = self.bot.get_command(lookup)
            if command and command.name.lower() != lookup.lower():
                return await _help_respond(
                    ctx,
                    f"`{prefix}{lookup}` is an alias of `{prefix}{command.name}`.\n"
                    f"Use `{prefix}help {command.name}` for usage, or `{prefix}aliases` to browse shortcuts.",
                )
            name = command.name if command else lookup
            category, meta = find_command_meta(name)
            if meta and can_see(meta, ctx.author, user_tier):
                return await _help_respond(ctx, embed=command_help_embed(meta, category, prefix, ctx.guild.id if ctx.guild else None))
            if meta:
                return await _help_respond(
                    ctx,
                    f"❌ `{prefix}{meta['name']}` needs **{TIER_LABELS.get(meta['tier'])}** or higher.",
                    ephemeral=True,
                )
            return await _help_respond(
                ctx,
                f"❓ No unique command called `{lookup}`. Try `{prefix}help` or `{prefix}aliases`.",
                ephemeral=True,
            )

        visible_categories = [
            cat for cat, cmds in COMMANDS_METADATA.items()
            if any(can_see(cmd, ctx.author, user_tier) for cmd in cmds)
        ]
        embed = discord.Embed(
            title="🦔 ZeroX Help",
            description=(
                "Pick a category, or look up one **unique** command.\n"
                f"Shortcuts live in `{prefix}aliases` / `/aliases`.\n\n"
                f"🛡️ **Your rank:** `{TIER_LABELS.get(user_tier, 'Unknown Access')}`\n"
                f"Mention someone **or type their name**. Times can be `10m`, `10 minutes`, or `1h 30m`."
            ),
            color=discord.Color.purple(),
        )
        embed.add_field(
            name="Quick examples",
            value=with_prefix(
                "• `!help timeout` — how to use one unique command\n"
                "• `!aliases` — every shortcut (`!to` → timeout)\n"
                "• `!timeout alex 10 minutes spam`\n"
                "• `!remind 10 minutes stretch`",
                prefix,
            ),
            inline=False,
        )
        embed.set_footer(text=f"ZeroX • prefix is {prefix} • unique commands only")

        view = HelpView(user_tier, visible_categories, ctx.author, prefix)
        msg = await _help_respond(ctx, embed=embed, view=view)
        await view.wait()
        view.disable_all()
        try:
            if isinstance(msg, discord.Message):
                await msg.edit(view=view)
            elif isinstance(msg, discord.Interaction):
                await msg.edit_original_response(view=view)
        except Exception:
            pass

    @bridge.bridge_command(
        name="aliases",
        description="List command aliases, or look one up: aliases to",
    )
    async def aliases(self, ctx, *, query: str = None):
        blocked = self._gate(ctx)
        if blocked:
            return await _help_respond(ctx, blocked, ephemeral=True)

        prefix = live_prefix(self.bot)
        pairs = _alias_map(self.bot)
        if query:
            lookup = query.strip().split()[0].lstrip("!/")
            command = self.bot.get_command(lookup)
            if command:
                if command.name.lower() != lookup.lower():
                    return await _help_respond(
                        ctx,
                        f"`{prefix}{lookup}` is an alias of `{prefix}{command.name}`.\n"
                        f"See `{prefix}help {command.name}`.",
                    )
                if command.aliases:
                    also = ", ".join(f"`{prefix}{alias}`" for alias in command.aliases)
                    return await _help_respond(
                        ctx,
                        f"`{prefix}{command.name}` aliases: {also}",
                    )
                return await _help_respond(ctx, f"`{prefix}{command.name}` has no aliases.")
            return await _help_respond(
                ctx,
                f"❓ No alias called `{lookup}`. Try `{prefix}aliases`.",
                ephemeral=True,
            )

        if not pairs:
            return await _help_respond(ctx, "No aliases are registered.")

        grouped = {}
        for alias, name in pairs:
            grouped.setdefault(name, []).append(alias)
        lines = [
            f"`{prefix}{name}` → " + ", ".join(f"`{prefix}{alias}`" for alias in aliases)
            for name, aliases in grouped.items()
        ]
        body = "\n".join(lines)
        if len(body) > 3900:
            body = body[:3899] + "…"
        embed = discord.Embed(
            title="🔗 Command Aliases",
            description=body,
            color=discord.Color.purple(),
        )
        embed.set_footer(text=f"{len(pairs)} shortcuts · {prefix}help for unique commands")
        await _help_respond(ctx, embed=embed)


def setup(bot):
    bot.help_command = None
    bot.add_cog(Help(bot))
