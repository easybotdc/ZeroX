from __future__ import annotations

import re

import discord
from discord.ext import commands


def _norm(value: str) -> str:
    return value.casefold().strip()


class FriendlyMember(commands.Converter):
    """Resolves a member from mention, ID, username, nickname, or partial name."""

    async def convert(self, ctx: commands.Context, argument: str) -> discord.Member:
        argument = argument.strip()
        try:
            return await commands.MemberConverter().convert(ctx, argument)
        except commands.BadArgument:
            pass

        if ctx.guild is None:
            raise commands.BadArgument("That command needs to be used in a server.")

        query = _norm(argument)
        if not query:
            raise commands.BadArgument("Tell me who. Mention them or type their name.")

        exact: list[discord.Member] = []
        partial: list[discord.Member] = []
        for member in ctx.guild.members:
            names = {_norm(member.name), _norm(member.display_name)}
            if member.global_name:
                names.add(_norm(member.global_name))
            if query in names:
                exact.append(member)
            elif len(query) >= 2 and any(query in name for name in names):
                partial.append(member)

        matches = exact or partial
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            preview = ", ".join(m.display_name for m in matches[:5])
            extra = "…" if len(matches) > 5 else ""
            raise commands.BadArgument(
                f"Several people match `{argument}` ({preview}{extra}). Mention the right one."
            )
        raise commands.BadArgument(
            f"Couldn't find anyone named `{argument}`. Mention them or use their ID."
        )


class FriendlyRole(commands.Converter):
    """Resolves a role from mention, ID, exact name, or partial name."""

    async def convert(self, ctx: commands.Context, argument: str) -> discord.Role:
        argument = argument.strip()
        try:
            role = await commands.RoleConverter().convert(ctx, argument)
            if role.is_default():
                raise commands.BadArgument("You cannot use @everyone here.")
            return role
        except commands.BadArgument as exc:
            if "everyone" in str(exc).lower() and "cannot use" in str(exc).lower():
                raise
            pass

        if ctx.guild is None:
            raise commands.BadArgument("That command needs to be used in a server.")

        query = _norm(argument)
        if not query:
            raise commands.BadArgument("Tell me which role. Mention it or type its name.")

        candidates = [role for role in ctx.guild.roles if not role.is_default()]
        exact = [role for role in candidates if _norm(role.name) == query]
        if len(exact) == 1:
            return exact[0]
        partial = [
            role for role in candidates
            if len(query) >= 2 and query in _norm(role.name)
        ]
        matches = exact or partial
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            preview = ", ".join(r.name for r in matches[:5])
            raise commands.BadArgument(
                f"Several roles match `{argument}` ({preview}). Mention the right one."
            )
        raise commands.BadArgument(
            f"Couldn't find a role named `{argument}`. Mention it or use its ID."
        )


async def split_member_role(ctx: commands.Context, spec: str) -> tuple[discord.Member, discord.Role]:
    """Parse `alex Bot Mod`, `@alex @Mod`, or `@Mod alex`."""
    spec = spec.strip()
    if not spec:
        raise commands.BadArgument("Tell me who and which role. Example: `give alex Bot Mod`.")

    member_ids = re.findall(r"<@!?(\d+)>", spec)
    role_ids = re.findall(r"<@&(\d+)>", spec)
    if member_ids and role_ids:
        member = ctx.guild.get_member(int(member_ids[0]))
        role = ctx.guild.get_role(int(role_ids[0]))
        if member and role:
            if role.is_default():
                raise commands.BadArgument("You cannot assign or remove @everyone.")
            return member, role

    tokens = spec.split()
    if len(tokens) < 2:
        raise commands.BadArgument("Tell me who and which role. Example: `give alex Bot Mod`.")

    member_conv = FriendlyMember()
    role_conv = FriendlyRole()
    for index in range(1, len(tokens)):
        left, right = " ".join(tokens[:index]), " ".join(tokens[index:])
        try:
            member, role = await member_conv.convert(ctx, left), await role_conv.convert(ctx, right)
            if role.is_default():
                raise commands.BadArgument("You cannot assign or remove @everyone.")
            return member, role
        except commands.BadArgument as exc:
            if "everyone" in str(exc).lower():
                raise
        try:
            role = await role_conv.convert(ctx, left)
            member = await member_conv.convert(ctx, right)
            if role.is_default():
                raise commands.BadArgument("You cannot assign or remove @everyone.")
            return member, role
        except commands.BadArgument as exc:
            if "everyone" in str(exc).lower():
                raise

    raise commands.BadArgument(
        "Couldn't tell who and which role. Try `give @user @Role` or `give alex Bot Mod`."
    )
