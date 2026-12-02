import discord
from discord.ext import commands
from database import get_db

db = get_db()

# Permission tiers
TIER_NO_ACCESS = 0
TIER_MEMBER = 1
TIER_MOD = 2
TIER_ADMIN = 3
TIER_CONTROLLER = 4

TIER_NAMES = {
    TIER_NO_ACCESS: "No Access",
    TIER_MEMBER: "Bot Member",
    TIER_MOD: "Bot Mod",
    TIER_ADMIN: "Bot Admin",
    TIER_CONTROLLER: "Bot Controller",
}

ROLE_NAME_MOD = "Bot Mod"
ROLE_NAME_ADMIN = "Bot Admin"
ROLE_NAME_CONTROLLER = "Bot Controller"


def _staff_role_ids(guild: discord.Guild) -> dict:
    """Role ids that grant each staff tier.

    Trusts the cached id only while that role still exists, and ALSO accepts any role whose name
    matches case-insensitively (old bug: a cache saved before the roles existed was trusted forever,
    so staff roles created later never counted). Refreshes the cache when it finds something better.
    """
    cached = db.get_guild_roles(guild.id) or (None, None, None)
    by_name: dict = {}
    for r in guild.roles:
        by_name.setdefault(r.name.strip().lower(), []).append(r)
    out = {}
    fresh = []
    for key, name, cid in (
        ("mod", ROLE_NAME_MOD, cached[0]),
        ("admin", ROLE_NAME_ADMIN, cached[1]),
        ("controller", ROLE_NAME_CONTROLLER, cached[2]),
    ):
        ids = {r.id for r in by_name.get(name.lower(), [])}
        valid_cached = cid if cid and guild.get_role(int(cid)) is not None else None
        if valid_cached:
            ids.add(int(valid_cached))
        out[key] = ids
        best = valid_cached or (max(by_name[name.lower()], key=lambda r: r.position).id if by_name.get(name.lower()) else None)
        fresh.append(best)
    if tuple(fresh) != tuple(cached):
        db.set_guild_roles(guild.id, *fresh)
    return out


def get_user_tier(member: discord.Member) -> int:
    """
    Resolves the permission tier of a member in a guild:
    - 4: Server Owner, Discord Administrator, or Bot Controller
    - 3: Bot Admin
    - 2: Bot Mod
    - 1: Bot Member (default, or custom member role if one is configured)
    - 0: No access (custom member role configured and user lacks it)
    """
    if not isinstance(member, discord.Member) or member.guild is None:
        return TIER_NO_ACCESS

    if member.guild.owner_id == member.id:
        return TIER_CONTROLLER
    try:
        if member.guild_permissions.administrator:
            return TIER_CONTROLLER  # they can already do everything on the server
    except AttributeError:
        pass

    role_ids = _staff_role_ids(member.guild)
    member_role_ids = {r.id for r in member.roles}

    if role_ids["controller"] & member_role_ids:
        return TIER_CONTROLLER
    if role_ids["admin"] & member_role_ids:
        return TIER_ADMIN
    if role_ids["mod"] & member_role_ids:
        return TIER_MOD

    custom_role_id = db.get_member_role(member.guild.id)
    if custom_role_id:
        if member.guild.get_role(int(custom_role_id)) is None:
            return TIER_MEMBER  # the gate role was deleted: don't lock everyone out
        return TIER_MEMBER if custom_role_id in member_role_ids else TIER_NO_ACCESS

    return TIER_MEMBER


def bot_can_moderate(guild: discord.Guild, target: discord.Member) -> bool:
    """Checks whether the bot itself has a high enough role to act on target."""
    me = guild.me
    if me is None:
        return False
    if target.id == guild.owner_id:
        return False
    return me.top_role > target.top_role


def is_moderatable(author: discord.Member, target: discord.Member) -> bool:
    """
    Checks if the target user can be moderated by the author based on:
    1. Bot permission tiers (target tier must be strictly less than author tier)
    2. Discord role hierarchy (target top role must be strictly less than author's,
       unless the author is the server owner)
    Nobody can moderate themselves, the server owner, or bots via this check.
    """
    if author.id == target.id:
        return False

    guild = author.guild
    if guild.me and target.id == guild.me.id:
        return False
    if author.id == guild.owner_id:
        return target.id != guild.owner_id

    if target.id == guild.owner_id:
        return False

    author_tier = get_user_tier(author)
    target_tier = get_user_tier(target)
    if target_tier >= author_tier:
        return False

    if target.top_role >= author.top_role:
        return False

    return True


def has_tier(required_tier: int):
    """Custom decorator for commands to enforce a minimum bot permission tier."""

    def predicate(ctx):
        if ctx.guild is None:
            raise commands.NoPrivateMessage("Commands can only be run in guilds.")

        tier = get_user_tier(ctx.author)
        if tier == TIER_NO_ACCESS:
            custom_role_id = db.get_member_role(ctx.guild.id)
            if custom_role_id:
                role = ctx.guild.get_role(custom_role_id)
                role_name = role.name if role else "the member role"
                raise commands.CheckFailure(
                    f"You do not have the required role ({role_name}) to use this bot."
                )
            raise commands.CheckFailure("You do not have permission to use this bot.")

        if tier < required_tier:
            req_name = TIER_NAMES.get(required_tier, "Unknown")
            raise commands.CheckFailure(
                f"You need **{req_name}** or higher for that. "
                f"You are currently **{TIER_NAMES.get(tier, 'Unknown')}**."
            )
        return True

    return commands.check(predicate)
