"""Server blueprints: build a complete server layout (roles, categories, channels, staff areas)
in one go. Only missing pieces are created; existing channels/roles with the same names are kept.
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.tools.common import parse_bool, result_json, spawn_background
from zeroai.tools.perms import bot_member, refuse

# channel spec: (name, type, flags) — flags: "staff" (staff-only), "readonly" (only staff can post)
Channel = tuple[str, str, str]

_STAFF = [("Admin", 0xE74C3C, "admin"), ("Moderator", 0x3498DB, "mod")]
BLUEPRINTS: dict[str, dict[str, Any]] = {
    "gaming": {
        "about": "Gaming community: LFG, clips, voice squads",
        "roles": _STAFF + [("Member", 0x95A5A6, "member"), ("Gamer", 0x9B59B6, "member"), ("Streamer", 0x6441A5, "member")],
        "categories": {
            "📌 Info": [("rules", "text", "readonly"), ("announcements", "news", "readonly"), ("roles", "text", "readonly")],
            "💬 Chat": [("general", "text", ""), ("memes", "text", ""), ("clips", "text", ""), ("looking-for-group", "text", "")],
            "🎮 Voice": [("Lobby", "voice", ""), ("Squad 1", "voice", ""), ("Squad 2", "voice", ""), ("AFK", "voice", "")],
            "🛡️ Staff": [("staff-chat", "text", "staff"), ("mod-log", "text", "staff"), ("Staff VC", "voice", "staff")],
        },
    },
    "community": {
        "about": "General community server",
        "roles": _STAFF + [("Member", 0x95A5A6, "member"), ("Events", 0xF1C40F, "member")],
        "categories": {
            "📌 Welcome": [("welcome", "text", "readonly"), ("rules", "text", "readonly"), ("announcements", "news", "readonly"), ("introductions", "text", "")],
            "💬 Community": [("general", "text", ""), ("off-topic", "text", ""), ("media", "text", ""), ("suggestions", "text", "")],
            "🎉 Events": [("events", "text", "readonly"), ("Events Stage", "stage", "")],
            "🔊 Voice": [("Hangout", "voice", ""), ("Chill", "voice", "")],
            "🛡️ Staff": [("staff-chat", "text", "staff"), ("mod-log", "text", "staff")],
        },
    },
    "study": {
        "about": "Study group / school server",
        "roles": _STAFF + [("Student", 0x2ECC71, "member"), ("Tutor", 0x1ABC9C, "member")],
        "categories": {
            "📌 Info": [("rules", "text", "readonly"), ("announcements", "news", "readonly"), ("resources", "text", "readonly")],
            "📚 Study": [("general", "text", ""), ("homework-help", "forum", ""), ("study-goals", "text", ""), ("off-topic", "text", "")],
            "🔇 Focus Rooms": [("Focus Room 1", "voice", ""), ("Focus Room 2", "voice", ""), ("Group Study", "voice", "")],
            "🛡️ Staff": [("staff-chat", "text", "staff"), ("mod-log", "text", "staff")],
        },
    },
    "creator": {
        "about": "Content creator / fan community",
        "roles": _STAFF + [("Member", 0x95A5A6, "member"), ("Supporter", 0xE91E63, "member"), ("Notifications", 0xF39C12, "member")],
        "categories": {
            "📌 Start Here": [("rules", "text", "readonly"), ("announcements", "news", "readonly"), ("new-uploads", "news", "readonly")],
            "💬 Community": [("general", "text", ""), ("fan-art", "text", ""), ("suggestions", "forum", ""), ("memes", "text", "")],
            "💎 Supporters": [("supporter-chat", "text", ""), ("Supporter VC", "voice", "")],
            "🔊 Voice": [("Hangout", "voice", ""), ("Watch Party", "voice", "")],
            "🛡️ Staff": [("staff-chat", "text", "staff"), ("mod-log", "text", "staff")],
        },
    },
    "support": {
        "about": "Product / customer support server",
        "roles": _STAFF + [("Support", 0x1ABC9C, "mod"), ("Customer", 0x95A5A6, "member")],
        "categories": {
            "📌 Info": [("welcome", "text", "readonly"), ("announcements", "news", "readonly"), ("faq", "text", "readonly"), ("status", "text", "readonly")],
            "🆘 Help": [("help-forum", "forum", ""), ("general", "text", ""), ("feedback", "forum", "")],
            "🛡️ Staff": [("staff-chat", "text", "staff"), ("mod-log", "text", "staff"), ("escalations", "text", "staff")],
        },
    },
    "minimal": {
        "about": "Small and simple: a few channels and a staff area",
        "roles": _STAFF + [("Member", 0x95A5A6, "member")],
        "categories": {
            "💬 Main": [("rules", "text", "readonly"), ("general", "text", ""), ("media", "text", ""), ("Voice", "voice", "")],
            "🛡️ Staff": [("staff-chat", "text", "staff")],
        },
    },
}

_PERMS = {
    "admin": discord.Permissions(administrator=True),
    "mod": discord.Permissions(
        kick_members=True, ban_members=True, moderate_members=True, manage_messages=True, manage_threads=True,
        manage_nicknames=True, view_audit_log=True, mute_members=True, move_members=True, deafen_members=True,
    ),
    "member": discord.Permissions.none(),
}


async def list_blueprints(guild: discord.Guild, **_: Any) -> str:
    out = {
        name: {
            "about": bp["about"],
            "roles": [r[0] for r in bp["roles"]],
            "categories": {c: [ch[0] for ch in chans] for c, chans in bp["categories"].items()},
        }
        for name, bp in BLUEPRINTS.items()
    }
    return result_json(True, action="list_blueprints", blueprints=out)


async def _build(guild: discord.Guild, bp: dict[str, Any], plan: dict[str, Any], report_to: Any, actor: str) -> dict[str, Any]:
    me = bot_member(guild)
    reason = f"ZeroX blueprint by {actor}"
    roles = {r.name.lower(): r for r in guild.roles}
    made_roles, made_channels, errors = [], [], []
    for name, color, kind in bp["roles"]:
        if name.lower() in roles:
            continue
        if kind == "admin" and (me is None or not me.guild_permissions.administrator):
            errors.append(f"@{name}: needs the bot to have Administrator")
            continue
        try:
            roles[name.lower()] = await guild.create_role(
                name=name, colour=discord.Colour(color), permissions=_PERMS[kind], hoist=kind != "member", reason=reason
            )
            made_roles.append(name)
        except discord.HTTPException as exc:
            errors.append(f"@{name}: {exc}")
    staff_roles = [roles[n.lower()] for n, _c, k in bp["roles"] if k in {"admin", "mod"} and n.lower() in roles]

    everyone = guild.default_role
    existing = {(c.name.lower(), getattr(c.category, "name", "").lower()) for c in guild.channels}
    for cat_name, chans in bp["categories"].items():
        cat = discord.utils.get(guild.categories, name=cat_name)
        staff_cat = all(f == "staff" for _n, _t, f in chans)
        if cat is None:
            ow: dict[Any, discord.PermissionOverwrite] = {}
            if staff_cat:
                ow[everyone] = discord.PermissionOverwrite(view_channel=False)
                for r in staff_roles:
                    ow[r] = discord.PermissionOverwrite(view_channel=True)
                if me is not None:
                    ow[me] = discord.PermissionOverwrite(view_channel=True, manage_channels=True)
            try:
                cat = await guild.create_category(cat_name, overwrites=ow, reason=reason)
                made_channels.append(cat_name)
            except discord.HTTPException as exc:
                errors.append(f"{cat_name}: {exc}")
                continue
        for name, kind, flag in chans:
            if (name.lower(), cat_name.lower()) in existing:
                continue
            ow = dict(cat.overwrites)
            if flag == "readonly":
                ow[everyone] = discord.PermissionOverwrite(send_messages=False, create_public_threads=False, add_reactions=True)
                for r in staff_roles:
                    ow[r] = discord.PermissionOverwrite(send_messages=True)
            try:
                if kind == "voice":
                    await guild.create_voice_channel(name, category=cat, overwrites=ow, reason=reason)
                elif kind == "stage":
                    await guild.create_stage_channel(name, category=cat, topic=name, overwrites=ow, reason=reason)
                elif kind == "forum":
                    await guild.create_forum_channel(name, category=cat, overwrites=ow, reason=reason)
                else:
                    ch = await guild.create_text_channel(name, category=cat, overwrites=ow, reason=reason)
                    if kind == "news" and "COMMUNITY" in {str(f).upper() for f in guild.features}:
                        try:
                            await ch.edit(type=discord.ChannelType.news)
                        except discord.HTTPException:
                            pass
                made_channels.append(name)
            except discord.HTTPException as exc:
                errors.append(f"#{name}: {exc}")
    summary = {"roles_created": made_roles, "channels_created": len(made_channels), "errors": errors[:10]}
    if report_to is not None and hasattr(report_to, "send"):
        text = f"🏗️ blueprint done: {len(made_roles)} role(s), {len(made_channels)} channel(s)"
        if errors:
            text += f" · {len(errors)} error(s): " + "; ".join(errors[:3])
        try:
            await report_to.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
    return summary


async def setup_server_blueprint(
    guild: discord.Guild,
    blueprint: str | None = None,
    dry_run: bool | str | None = True,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Build a full server layout from a blueprint (gaming, community, study, creator, support, minimal).
    Dry run by default; only missing roles/channels are created."""
    if requester is None:
        return refuse("internal: missing requester")
    key = (blueprint or "").strip().lower()
    if key not in BLUEPRINTS:
        return refuse(f"blueprint must be one of: {', '.join(BLUEPRINTS)}")
    bp = BLUEPRINTS[key]
    role_names = {r.name.lower() for r in guild.roles}
    existing = {(c.name.lower(), getattr(c.category, "name", "").lower()) for c in guild.channels}
    new_roles = [r[0] for r in bp["roles"] if r[0].lower() not in role_names]
    new_channels = [
        f"{cat}/{n}" for cat, chans in bp["categories"].items() for n, _t, _f in chans if (n.lower(), cat.lower()) not in existing
    ]
    if parse_bool(dry_run, True):
        return result_json(
            True, action="setup_server_blueprint", dry_run=True, blueprint=key, would_create_roles=new_roles,
            would_create_channels=new_channels, hint="run again with dry_run=false to build it",
        )
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.administrator or (me.guild_permissions.manage_channels and me.guild_permissions.manage_roles)):
        return refuse("bot needs Manage Channels + Manage Roles")
    spawn_background(_build(guild, bp, {}, current_channel, str(requester)), name=f"zeroai-blueprint-{guild.id}")
    return result_json(
        True, action="setup_server_blueprint", blueprint=key, started_in_background=True,
        roles=len(new_roles), channels=len(new_channels), hint="building now — I'll post here when it's done",
    )
