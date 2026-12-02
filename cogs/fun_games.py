import discord
from discord.ext import commands
import random
import aiohttp
import html
import re
import hashlib
from utils.permissions import has_tier, TIER_MEMBER
from utils.helpers import split_choices
from utils.converters import FriendlyMember

# --- Tic-Tac-Toe Game Implementation ---

class TicTacToeButton(discord.ui.Button):
    def __init__(self, x: int, y: int):
        super().__init__(style=discord.ButtonStyle.secondary, label="\u200b", row=y)
        self.x = x
        self.y = y

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        
        # Check current turn user
        current_player = view.player_x if view.current_turn == "X" else view.player_o
        if interaction.user != current_player:
            return await interaction.response.send_message("❌ It is not your turn!", ephemeral=True)

        # Apply move
        view.board[self.y][self.x] = view.current_turn
        self.label = view.current_turn
        self.disabled = True
        self.style = discord.ButtonStyle.danger if view.current_turn == "X" else discord.ButtonStyle.success

        # Check outcomes
        winner = view.check_winner()
        if winner:
            view.disable_all()
            winner_user = view.player_x if winner == "X" else view.player_o
            embed = discord.Embed(
                title="🏆 Tic-Tac-Toe Victory!",
                description=f"🎉 {winner_user.mention} (**{winner}**) has won the game!",
                color=discord.Color.gold()
            )
            await interaction.response.edit_message(embed=embed, view=view)
            view.stop()
        elif view.is_draw():
            view.disable_all()
            embed = discord.Embed(
                title="🤝 Tic-Tac-Toe Draw",
                description="No moves left. The match ends in a **draw**!",
                color=discord.Color.light_grey()
            )
            await interaction.response.edit_message(embed=embed, view=view)
            view.stop()
        else:
            # Switch turn
            view.current_turn = "O" if view.current_turn == "X" else "X"
            next_player = view.player_x if view.current_turn == "X" else view.player_o
            embed = discord.Embed(
                title="🎮 Tic-Tac-Toe",
                description=f"❌ {view.player_x.mention} vs {view.player_o.mention} ⭕\n\n**Turn:** {next_player.mention} (**{view.current_turn}**)",
                color=discord.Color.blue()
            )
            await interaction.response.edit_message(embed=embed, view=view)

class TicTacToeView(discord.ui.View):
    def __init__(self, player_x: discord.Member, player_o: discord.Member):
        super().__init__(timeout=180.0)
        self.player_x = player_x
        self.player_o = player_o
        self.current_turn = "X"
        self.board = [["" for _ in range(3)] for _ in range(3)]

        # Add 9 buttons
        for y in range(3):
            for x in range(3):
                self.add_item(TicTacToeButton(x, y))

    def disable_all(self):
        for item in self.children:
            item.disabled = True

    def check_winner(self):
        # Rows
        for row in self.board:
            if row[0] == row[1] == row[2] != "":
                return row[0]
        # Columns
        for col in range(3):
            if self.board[0][col] == self.board[1][col] == self.board[2][col] != "":
                return self.board[0][col]
        # Diagonals
        if self.board[0][0] == self.board[1][1] == self.board[2][2] != "":
            return self.board[0][0]
        if self.board[0][2] == self.board[1][1] == self.board[2][0] != "":
            return self.board[0][2]
        return None

    def is_draw(self):
        for row in self.board:
            for cell in row:
                if cell == "":
                    return False
        return True

    async def on_timeout(self):
        # The tictactoe command edits the message after view.wait() returns (it owns the message)
        self.disable_all()

# --- Trivia Game Implementation ---

class TriviaButton(discord.ui.Button):
    def __init__(self, label: str, is_correct: bool, correct_answer: str):
        super().__init__(style=discord.ButtonStyle.secondary, label=label)
        self.is_correct = is_correct
        self.correct_answer = correct_answer

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        
        if self.is_correct:
            # Correct answer! Disable all and announce
            view.disable_all()
            self.style = discord.ButtonStyle.success
            
            embed = discord.Embed(
                title="✅ Correct Answer!",
                description=f"🎉 {interaction.user.mention} correctly answered: **{self.correct_answer}**!",
                color=discord.Color.green()
            )
            await interaction.response.edit_message(embed=embed, view=view)
            view.stop()
        else:
            # Incorrect answer! Disable this button and announce
            self.style = discord.ButtonStyle.danger
            self.disabled = True
            
            await interaction.response.edit_message(view=view)
            await interaction.followup.send(f"❌ {interaction.user.mention}, that is incorrect! Try another option.", ephemeral=True)

class TriviaView(discord.ui.View):
    def __init__(self, options: list, correct_answer: str):
        super().__init__(timeout=30.0) # 30 seconds to answer
        
        # Build buttons dynamically
        for opt in options:
            self.add_item(TriviaButton(
                label=opt,
                is_correct=(opt == correct_answer),
                correct_answer=correct_answer
            ))

    def disable_all(self):
        for item in self.children:
            item.disabled = True

# --- Fun Games Cog ---

class FunGames(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="trivia", description="Starts a multiple-choice trivia challenge.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 5, commands.BucketType.channel)
    async def trivia(self, ctx):
        async with ctx.typing():
            url = "https://opentdb.com/api.php?amount=1&type=multiple"
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                try:
                    async with session.get(url) as r:
                        if r.status != 200:
                            return await ctx.send("❌ Could not fetch a trivia question right now.")
                        data = await r.json()
                except Exception:
                    return await ctx.send("❌ Could not fetch a trivia question right now.")

            results = data.get("results", [])
            if not results:
                return await ctx.send("❌ Could not load trivia question.")

            q_data = results[0]
            question = html.unescape(q_data["question"])
            correct_answer = html.unescape(q_data["correct_answer"])
            incorrect_answers = [html.unescape(ans) for ans in q_data["incorrect_answers"]]
            category = html.unescape(q_data["category"])
            difficulty = q_data["difficulty"].capitalize()

            # Compile options and shuffle
            options = incorrect_answers + [correct_answer]
            random.shuffle(options)
            
            # Prevent options longer than 80 chars (discord button label limit)
            options = [opt[:80] for opt in options]
            # Make sure correct answer corresponds to truncated version if needed
            correct_answer = correct_answer[:80]

            embed = discord.Embed(
                title="🧠 Trivia Challenge",
                description=f"**{question}**",
                color=discord.Color.blue()
            )
            embed.add_field(name="Category", value=category, inline=True)
            embed.add_field(name="Difficulty", value=difficulty, inline=True)
            embed.set_footer(text="Click a button below to answer! (First correct click wins)")

            view = TriviaView(options, correct_answer)
            msg = await ctx.send(embed=embed, view=view)
            
            # Wait for view to finish
            await view.wait()
            # If timeout occurred, edit message
            if not any(item.style == discord.ButtonStyle.success for item in view.children):
                view.disable_all()
                embed.description += f"\n\n⏰ **Time's up!** The correct answer was **{correct_answer}**."
                embed.color = discord.Color.red()
                try:
                    await msg.edit(embed=embed, view=view)
                except discord.HTTPException:
                    pass

    @commands.command(name="tictactoe", aliases=["ttt"], description="Play Tic-Tac-Toe against another member.")
    @has_tier(TIER_MEMBER)
    async def tictactoe(self, ctx, member: FriendlyMember):
        if member.bot:
            return await ctx.send("❌ You cannot play Tic-Tac-Toe against a bot.")
        if member.id == ctx.author.id:
            return await ctx.send("❌ You cannot play Tic-Tac-Toe against yourself.")

        embed = discord.Embed(
            title="🎮 Tic-Tac-Toe Challenge",
            description=f"❌ {ctx.author.mention} vs {member.mention} ⭕\n\n**Turn:** {ctx.author.mention} (**X**)",
            color=discord.Color.blue()
        )
        
        view = TicTacToeView(ctx.author, member)
        msg = await ctx.send(embed=embed, view=view)
        
        await view.wait()
        
        # Check if view timed out without finishing
        if not view.check_winner() and not view.is_draw():
            view.disable_all()
            embed.description = "⏰ **Game timed out.** Match abandoned."
            embed.color = discord.Color.red()
            try:
                await msg.edit(embed=embed, view=view)
            except discord.HTTPException:
                pass

    @commands.command(
        name="rps", description="Play Rock-Paper-Scissors against ZeroX.",
        extras={"usage": "rps rock", "example": "rps scissors"},
    )
    @has_tier(TIER_MEMBER)
    async def rps(self, ctx, choice: str):
        aliases = {"r": "rock", "p": "paper", "s": "scissors", "scissor": "scissors"}
        choice = aliases.get(choice.strip().lower(), choice.strip().lower())
        valid = ["rock", "paper", "scissors"]
        if choice not in valid:
            return await ctx.send("❌ Pick `rock`, `paper`, or `scissors` (or `r` / `p` / `s`).")

        bot_choice = random.choice(valid)
        
        # Match outcomes
        if choice == bot_choice:
            result = "It's a draw! 🤝"
            color = discord.Color.light_grey()
        elif (choice == "rock" and bot_choice == "scissors") or \
             (choice == "paper" and bot_choice == "rock") or \
             (choice == "scissors" and bot_choice == "paper"):
            result = "You win! 🎉"
            color = discord.Color.green()
        else:
            result = "ZeroX wins! 🦈"
            color = discord.Color.red()

        embed = discord.Embed(
            title="🪨 Rock, Paper, Scissors ✂️",
            description=f"**Your Choice:** `{choice.capitalize()}`\n**Bot's Choice:** `{bot_choice.capitalize()}`\n\n**Result:** {result}",
            color=color
        )
        await ctx.send(embed=embed)

    @commands.command(name="coinflip", aliases=["flip"], description="Flips a coin.")
    @has_tier(TIER_MEMBER)
    async def coinflip(self, ctx):
        outcome = random.choice(["Heads", "Tails"])
        embed = discord.Embed(
            title="🪙 Coin Flip",
            description=f"The coin spun in the air and landed on:\n**{outcome}**!",
            color=discord.Color.gold()
        )
        await ctx.send(embed=embed)

    @commands.command(
        name="roll", description="Rolls dice. `2d6`, `d20`, or just `20`.",
        extras={"usage": "roll [2d6]", "example": "roll 20"},
    )
    @has_tier(TIER_MEMBER)
    async def roll(self, ctx, notation: str = "1d6"):
        token = notation.lower().strip()
        if token.isdigit():
            token = f"1d{token}"
        match = re.match(r'^(\d+)?d(\d+)$', token)
        if not match:
            return await ctx.send("❌ Use dice like `2d6`, `d20`, or just `20`.")
            
        num_dice = int(match.group(1)) if match.group(1) else 1
        sides = int(match.group(2))

        if num_dice <= 0 or sides <= 0:
            return await ctx.send("❌ Dice count and sides must be greater than zero.")
        if num_dice > 50:
            return await ctx.send("❌ You cannot roll more than 50 dice at once.")
        if sides > 1000:
            return await ctx.send("❌ Dice sides cannot exceed 1000.")

        rolls = [random.randint(1, sides) for _ in range(num_dice)]
        total = sum(rolls)
        
        embed = discord.Embed(
            title="🎲 Dice Roll",
            description=f"Rolling `{token}`:\n\n**Rolls:** {rolls}\n**Total:** `{total}`",
            color=discord.Color.purple()
        )
        await ctx.send(embed=embed)

    @commands.command(name="joke", description="Tells a random safe joke.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def joke(self, ctx):
        async with ctx.typing():
            url = "https://v2.jokeapi.dev/joke/Any?safe-mode"
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                try:
                    async with session.get(url) as r:
                        if r.status != 200:
                            raise Exception()
                        data = await r.json()
                except Exception:
                    # local fallback
                    jokes = [
                        ("Why do programmers wear glasses?", "Because they can't C#!"),
                        ("How many programmers does it take to change a light bulb?", "None, that's a hardware problem."),
                        ("What is a programmer's favorite hangout place?", "Foo Bar")
                    ]
                    j = random.choice(jokes)
                    embed = discord.Embed(title="😄 Random Joke", description=f"**{j[0]}**\n\n*{j[1]}*", color=discord.Color.purple())
                    return await ctx.send(embed=embed)

            embed = discord.Embed(title="😄 Random Joke", color=discord.Color.purple())
            if data.get("type") == "single" and data.get("joke"):
                embed.description = data["joke"]
            elif data.get("setup") and data.get("delivery"):
                embed.description = f"**{data['setup']}**\n\n*{data['delivery']}*"
            else:
                embed.description = "I couldn't find a joke just now. Try again."
                
            await ctx.send(embed=embed)

    @commands.command(name="meme", description="Fetches a random meme from Reddit.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def meme(self, ctx):
        async with ctx.typing():
            url = "https://meme-api.com/gimme"
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                try:
                    async with session.get(url) as r:
                        if r.status != 200:
                            raise Exception()
                        data = await r.json()
                    if data.get("nsfw"):
                        raise Exception()
                except Exception:
                    # fallback
                    embed = discord.Embed(
                        title="💻 Developer Meme (Fallback)",
                        description="*\"There are 10 types of people in the world: those who understand binary, and those who don't.\"*",
                        color=discord.Color.purple()
                    )
                    return await ctx.send(embed=embed)

            embed = discord.Embed(
                title=data.get("title", "Reddit Meme"),
                url=data.get("postLink", None),
                color=discord.Color.purple()
            )
            embed.set_image(url=data.get("url"))
            embed.set_footer(text=f"r/{data.get('subreddit')} • Ups: {data.get('ups')}")
            await ctx.send(embed=embed)

    @commands.command(name="8ball", description="Ask the magic 8-ball a question.")
    @has_tier(TIER_MEMBER)
    async def eight_ball(self, ctx, *, question: str = "Will things work out?"):
        answers = [
            "It is certain.", "Without a doubt.", "Yes, definitely.", "You may rely on it.",
            "As I see it, yes.", "Most likely.", "Outlook good.", "Yes.",
            "Reply hazy, try again.", "Ask again later.", "Better not tell you now.",
            "Cannot predict now.", "Concentrate and ask again.",
            "Don't count on it.", "My reply is no.", "My sources say no.",
            "Outlook not so good.", "Very doubtful.",
        ]
        embed = discord.Embed(
            title="🎱 Magic 8-Ball",
            description=f"**Q:** {question}\n**A:** {random.choice(answers)}",
            color=discord.Color.dark_purple(),
        )
        await ctx.send(embed=embed)

    @commands.command(
        name="choose", aliases=["pick"],
        description="Picks one option. Use commas, `or`, or just spaces.",
        extras={"usage": "choose pizza tacos", "example": "choose pizza or tacos"},
    )
    @has_tier(TIER_MEMBER)
    async def choose(self, ctx, *, options: str):
        choices = split_choices(options)
        if len(choices) < 2:
            return await ctx.send("❌ Give me at least two options. Example: `choose pizza tacos` or `choose pizza or tacos`.")
        embed = discord.Embed(
            title="🤔 ZeroX picks...",
            description=f"**{random.choice(choices)}**",
            color=discord.Color.teal(),
        )
        await ctx.send(embed=embed)

    @commands.command(name="rate", description="Rates anything from 0 to 100.")
    @has_tier(TIER_MEMBER)
    async def rate(self, ctx, *, thing: str):
        seed = f"{ctx.guild.id}:{thing.casefold()}".encode("utf-8")
        score = int.from_bytes(hashlib.sha256(seed).digest()[:2], "big") % 101
        await ctx.send(f"📈 I rate **{thing}** a **{score}/100**.")

    @commands.command(name="ship", description="Calculates a totally scientific compatibility score.")
    @has_tier(TIER_MEMBER)
    async def ship(
        self,
        ctx,
        first: FriendlyMember,
        second: FriendlyMember = None,
    ):
        second = second or ctx.author
        ordered_ids = sorted((first.id, second.id))
        seed = f"{ctx.guild.id}:{ordered_ids[0]}:{ordered_ids[1]}".encode("utf-8")
        score = int.from_bytes(hashlib.sha256(seed).digest()[:2], "big") % 101
        hearts = "❤️" if score >= 75 else "💞" if score >= 50 else "💛" if score >= 25 else "💔"
        await ctx.send(
            f"{hearts} {first.mention} + {second.mention} = **{score}% compatible**"
        )

    @commands.command(name="hug", description="Gives another member a friendly hug.")
    @has_tier(TIER_MEMBER)
    async def hug(self, ctx, member: FriendlyMember):
        if member.id == ctx.author.id:
            return await ctx.send(f"🤗 {ctx.author.mention} gives themselves a hug!")
        await ctx.send(f"🤗 {ctx.author.mention} gives {member.mention} a warm hug!")

    @commands.command(name="pat", description="Gives another member a pat.")
    @has_tier(TIER_MEMBER)
    async def pat(self, ctx, member: FriendlyMember):
        await ctx.send(f"🫶 {ctx.author.mention} pats {member.mention}.")

    @commands.command(name="compliment", description="Gives a member a random compliment.")
    @has_tier(TIER_MEMBER)
    async def compliment(self, ctx, member: FriendlyMember = None):
        member = member or ctx.author
        lines = [
            "you're genuinely fun to have around.",
            "you make this server better.",
            "your vibe is excellent today.",
            "you have great taste.",
            "you're doing better than you think.",
        ]
        await ctx.send(f"💛 {member.mention}, {random.choice(lines)}")

    @commands.command(name="slots", description="Spins a tiny slot machine.")
    @has_tier(TIER_MEMBER)
    async def slots(self, ctx):
        icons = ["🍒", "🍋", "🍇", "⭐", "7️⃣"]
        spin = [random.choice(icons) for _ in range(3)]
        jackpot = len(set(spin)) == 1
        result = "JACKPOT!" if jackpot else "Nice spin." if len(set(spin)) == 2 else "Try again."
        await ctx.send(f"🎰 {' '.join(spin)}\n{result}")

    @commands.command(name="reverse", description="Reverses your text.")
    @has_tier(TIER_MEMBER)
    async def reverse(self, ctx, *, text: str):
        await ctx.send(text[::-1][:2000])

    @commands.command(name="clap", description="Puts 👏 between words.")
    @has_tier(TIER_MEMBER)
    async def clap(self, ctx, *, text: str):
        clapped = " 👏 ".join(text.split())
        await ctx.send(clapped[:2000] or "👏")

    async def _animal(self, ctx, url: str, key: str, title: str):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status != 200:
                        return await ctx.send("❌ Couldn't fetch a picture right now.")
                    data = await resp.json()
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return await ctx.send("❌ Couldn't fetch a picture right now.")
        image = data[0][key] if isinstance(data, list) else data.get(key)
        if not image:
            return await ctx.send("❌ Couldn't fetch a picture right now.")
        embed = discord.Embed(title=title, color=discord.Color.random())
        embed.set_image(url=image)
        await ctx.send(embed=embed)

    @commands.command(name="cat", description="Sends a random cat picture.")
    @has_tier(TIER_MEMBER)
    async def cat(self, ctx):
        await self._animal(ctx, "https://api.thecatapi.com/v1/images/search", "url", "🐱 Cat")

    @commands.command(name="dog", description="Sends a random dog picture.")
    @has_tier(TIER_MEMBER)
    async def dog(self, ctx):
        await self._animal(ctx, "https://dog.ceo/api/breeds/image/random", "message", "🐶 Dog")

    @commands.command(name="fox", description="Sends a random fox picture.")
    @has_tier(TIER_MEMBER)
    async def fox(self, ctx):
        await self._animal(ctx, "https://randomfox.ca/floof/", "image", "🦊 Fox")

    @commands.command(name="duck", description="Sends a random duck picture.")
    @has_tier(TIER_MEMBER)
    async def duck(self, ctx):
        await self._animal(ctx, "https://random-d.uk/api/random", "url", "🦆 Duck")

    @commands.command(name="fact", description="Shares a random fun fact.")
    @has_tier(TIER_MEMBER)
    async def fact(self, ctx):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://uselessfacts.jsph.pl/api/v2/facts/random",
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    data = await resp.json() if resp.status == 200 else {}
        except (aiohttp.ClientError, TimeoutError, ValueError):
            data = {}
        text = data.get("text") or random.choice([
            "Honey never spoils.",
            "Octopuses have three hearts.",
            "Bananas are berries, but strawberries are not.",
        ])
        await ctx.send(f"📘 {text}")

    @commands.command(name="quote", description="Shares a short quote.")
    @has_tier(TIER_MEMBER)
    async def quote(self, ctx):
        quotes = [
            ("The only way to do great work is to love what you do.", "Steve Jobs"),
            ("In the middle of difficulty lies opportunity.", "Albert Einstein"),
            ("What we think, we become.", "Buddha"),
            ("Be yourself; everyone else is already taken.", "Oscar Wilde"),
            ("It always seems impossible until it's done.", "Nelson Mandela"),
        ]
        text, author = random.choice(quotes)
        await ctx.send(f"💬 *{text}*\n— {author}")

    @commands.command(name="advice", description="Gives a short piece of advice.")
    @has_tier(TIER_MEMBER)
    async def advice(self, ctx):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://api.adviceslip.com/advice",
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    data = await resp.json(content_type=None) if resp.status == 200 else {}
        except (aiohttp.ClientError, TimeoutError, ValueError):
            data = {}
        text = (data.get("slip") or {}).get("advice") or "Drink some water and take a short break."
        await ctx.send(f"💡 {text}")

    @commands.command(name="wyr", description="Asks a would-you-rather question.")
    @has_tier(TIER_MEMBER)
    async def wyr(self, ctx):
        pairs = [
            ("always be 10 minutes early", "always be 10 minutes late"),
            ("have unlimited pizza", "have unlimited tacos"),
            ("be able to fly", "be able to turn invisible"),
            ("live without music", "live without movies"),
            ("have more time", "have more money"),
        ]
        a, b = random.choice(pairs)
        await ctx.send(f"🤷 Would you rather **{a}** or **{b}**?")

    @commands.command(
        name="hangman",
        description="Starts hangman, or guesses a letter.",
        extras={"usage": "hangman [letter]", "example": "hangman e"},
    )
    @has_tier(TIER_MEMBER)
    async def hangman(self, ctx, letter: str = None):
        games = getattr(self, "_hangman", {})
        self._hangman = games
        key = ctx.channel.id
        if letter is None:
            word = random.choice([
                "urchin", "discord", "python", "banana", "galaxy",
                "puzzle", "rocket", "garden", "castle", "wizard",
            ])
            games[key] = {"word": word, "guessed": set(), "misses": 0}
            return await ctx.send(f"🪢 Hangman started. `{_hangman_board(games[key])}`\nGuess with `hangman e`.")
        game = games.get(key)
        if not game:
            return await ctx.send("No hangman game here. Start one with `hangman`.")
        guess = letter.strip().lower()
        if len(guess) != 1 or not guess.isalpha():
            return await ctx.send("❌ Guess a single letter.")
        if guess in game["guessed"]:
            return await ctx.send("You already guessed that letter.")
        game["guessed"].add(guess)
        if guess not in game["word"]:
            game["misses"] += 1
        board = _hangman_board(game)
        if all(ch in game["guessed"] for ch in game["word"]):
            games.pop(key, None)
            return await ctx.send(f"🎉 You got it! The word was **{game['word']}**.")
        if game["misses"] >= 6:
            games.pop(key, None)
            return await ctx.send(f"💀 Out of guesses. The word was **{game['word']}**.")
        await ctx.send(f"`{board}` · misses {game['misses']}/6")

    @commands.command(
        name="connect4",
        description="Play Connect 4 against another member.",
        extras={"usage": "connect4 @user", "example": "connect4 alex"},
    )
    @has_tier(TIER_MEMBER)
    async def connect4(self, ctx, member: FriendlyMember):
        if member.bot or member.id == ctx.author.id:
            return await ctx.send("❌ Challenge another person, not yourself or a bot.")
        view = ConnectFourView(ctx.author, member)
        await ctx.send(f"🔴 {ctx.author.mention} vs 🟡 {member.mention}", embed=view.embed(), view=view)

    @commands.command(name="minesweeper", description="Sends a spoiler minesweeper grid.")
    @has_tier(TIER_MEMBER)
    async def minesweeper(self, ctx):
        size, bombs = 5, 5
        cells = {(x, y) for x in range(size) for y in range(size)}
        mine_set = set(random.sample(list(cells), bombs))
        rows = []
        for y in range(size):
            row = []
            for x in range(size):
                if (x, y) in mine_set:
                    row.append("||💣||")
                    continue
                count = sum((x + dx, y + dy) in mine_set for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                row.append(f"||{count}||" if count else "||0️⃣||")
            rows.append(" ".join(row))
        await ctx.send("💣 Minesweeper — click the spoilers:\n" + "\n".join(rows))

    @commands.command(
        name="guess",
        description="Guess a number from 1 to 100, or start a new game.",
        extras={"usage": "guess [number]", "example": "guess 50"},
    )
    @has_tier(TIER_MEMBER)
    async def guess(self, ctx, number: str = None):
        games = getattr(self, "_guess", {})
        self._guess = games
        key = (ctx.channel.id, ctx.author.id)
        if number is None:
            games[key] = {"secret": random.randint(1, 100), "tries": 0}
            return await ctx.send("🔢 I'm thinking of a number from 1 to 100. Guess with `guess 50`.")
        game = games.get(key)
        if not game:
            return await ctx.send("No game yet. Start one with `guess`.")
        if not number.isdigit():
            return await ctx.send("❌ Guess a number from 1 to 100.")
        value = int(number)
        if value < 1 or value > 100:
            return await ctx.send("❌ Guess a number from 1 to 100.")
        game["tries"] += 1
        if value == game["secret"]:
            games.pop(key, None)
            return await ctx.send(f"🎯 Correct! It was **{value}**. Tries: {game['tries']}.")
        if game["tries"] >= 8:
            secret = game["secret"]
            games.pop(key, None)
            return await ctx.send(f"💀 Out of tries. It was **{secret}**.")
        hint = "higher" if value < game["secret"] else "lower"
        await ctx.send(f"Try **{hint}**. {8 - game['tries']} tries left.")

    @commands.command(
        name="emojify",
        description="Turns letters into regional-indicator emojis.",
        extras={"usage": "emojify text", "example": "emojify hello"},
    )
    @has_tier(TIER_MEMBER)
    async def emojify(self, ctx, *, text: str):
        out = []
        for ch in text.lower():
            if "a" <= ch <= "z":
                out.append(chr(0x1F1E6 + ord(ch) - ord("a")))
            elif ch == " ":
                out.append("  ")
            else:
                out.append(ch)
        await ctx.send("".join(out)[:2000] or "❓")

    @commands.command(
        name="mock",
        description="Writes text in sPonGeBoB cAsE.",
        extras={"usage": "mock text", "example": "mock I am very serious"},
    )
    @has_tier(TIER_MEMBER)
    async def mock(self, ctx, *, text: str):
        mocked = "".join(ch.upper() if i % 2 else ch.lower() for i, ch in enumerate(text))
        await ctx.send(mocked[:2000])

    @commands.command(
        name="owo",
        description="OwO-ifies your text.",
        extras={"usage": "owo text", "example": "owo hello there"},
    )
    @has_tier(TIER_MEMBER)
    async def owo(self, ctx, *, text: str):
        swapped = text.replace("r", "w").replace("l", "w").replace("R", "W").replace("L", "W")
        await ctx.send(f"{swapped} owo"[:2000])

    @commands.command(name="slap", description="Slaps another member (playfully).")
    @has_tier(TIER_MEMBER)
    async def slap(self, ctx, member: FriendlyMember):
        await ctx.send(f"👋 {ctx.author.mention} slaps {member.mention} with a trout.")

    @commands.command(name="kiss", description="Sends a friendly kiss.")
    @has_tier(TIER_MEMBER)
    async def kiss(self, ctx, member: FriendlyMember):
        await ctx.send(f"😘 {ctx.author.mention} sends {member.mention} a kiss.")

    @commands.command(name="poke", description="Pokes another member.")
    @has_tier(TIER_MEMBER)
    async def poke(self, ctx, member: FriendlyMember):
        await ctx.send(f"👉 {ctx.author.mention} pokes {member.mention}.")

    @commands.command(name="highfive", description="High-fives another member.")
    @has_tier(TIER_MEMBER)
    async def highfive(self, ctx, member: FriendlyMember):
        await ctx.send(f"🙌 {ctx.author.mention} high-fives {member.mention}!")

    @commands.command(name="wave", description="Waves at another member.")
    @has_tier(TIER_MEMBER)
    async def wave(self, ctx, member: FriendlyMember):
        await ctx.send(f"👋 {ctx.author.mention} waves at {member.mention}.")

    @commands.command(name="cookie", description="Gives someone a cookie.")
    @has_tier(TIER_MEMBER)
    async def cookie(self, ctx, member: FriendlyMember):
        await ctx.send(f"🍪 {ctx.author.mention} gives {member.mention} a cookie.")


def _hangman_board(game: dict) -> str:
    return " ".join(ch if ch in game["guessed"] else "_" for ch in game["word"])


class ConnectFourButton(discord.ui.Button):
    def __init__(self, column: int):
        super().__init__(style=discord.ButtonStyle.secondary, label=str(column + 1), row=0 if column < 5 else 1)
        self.column = column

    async def callback(self, interaction: discord.Interaction):
        view: ConnectFourView = self.view
        if interaction.user != view.current:
            return await interaction.response.send_message("❌ It is not your turn.", ephemeral=True)
        if not view.drop(self.column):
            return await interaction.response.send_message("That column is full.", ephemeral=True)
        winner = view.winner()
        if winner or view.full():
            for child in view.children:
                child.disabled = True
            view.stop()
            if winner:
                text = f"{'🔴' if winner == 'R' else '🟡'} {view.current.mention} wins!"
            else:
                text = "It's a draw."
            return await interaction.response.edit_message(content=text, embed=view.embed(), view=view)
        view.swap()
        await interaction.response.edit_message(
            content=f"{'🔴' if view.token == 'R' else '🟡'} {view.current.mention}'s turn",
            embed=view.embed(),
            view=view,
        )


class ConnectFourView(discord.ui.View):
    def __init__(self, player_r: discord.Member, player_y: discord.Member):
        super().__init__(timeout=180)
        self.player_r = player_r
        self.player_y = player_y
        self.token = "R"
        self.current = player_r
        self.board = [[" " for _ in range(7)] for _ in range(6)]
        for column in range(7):
            self.add_item(ConnectFourButton(column))

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True

    def drop(self, column: int) -> bool:
        for row in range(5, -1, -1):
            if self.board[row][column] == " ":
                self.board[row][column] = self.token
                return True
        return False

    def swap(self):
        if self.token == "R":
            self.token = "Y"
            self.current = self.player_y
        else:
            self.token = "R"
            self.current = self.player_r

    def full(self) -> bool:
        return all(cell != " " for row in self.board for cell in row)

    def winner(self):
        grid = self.board
        directions = ((0, 1), (1, 0), (1, 1), (1, -1))
        for y, row in enumerate(grid):
            for x, cell in enumerate(row):
                if cell == " ":
                    continue
                for dy, dx in directions:
                    if all(
                        0 <= y + dy * i < 6
                        and 0 <= x + dx * i < 7
                        and grid[y + dy * i][x + dx * i] == cell
                        for i in range(4)
                    ):
                        return cell
        return None

    def embed(self) -> discord.Embed:
        icons = {"R": "🔴", "Y": "🟡", " ": "⬛"}
        body = "\n".join("".join(icons[cell] for cell in row) for row in self.board)
        return discord.Embed(title="Connect 4", description=body, color=discord.Color.blurple())


def setup(bot):
    bot.add_cog(FunGames(bot))
