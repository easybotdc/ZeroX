"""HTML game & web page maker.

- Built-in templates (snake, pong, breakout, flappy, 2048, …) render instantly at zero AI cost.
- Anything else is written by the AI as ONE self-contained HTML file, built in the background
  (long outputs take a minute or two) and posted to the channel as an .html attachment.
- Projects are versioned: edit with plain-English changes, re-post any version, or revert.

Every file gets a strict Content-Security-Policy injected, so a downloaded game can't load
remote scripts or phone home, whatever the model wrote.
"""

from __future__ import annotations

import io
import logging
import re
from typing import Any

import discord

from zeroai.ai.budget import over_budget
from zeroai.core.runtime import get_bot
from zeroai.storage.db import db
from zeroai.tools.common import messageable, result_json, spawn_background
from zeroai.tools.creative.game_templates import CSP, GAMES, render_template, slugify
from zeroai.tools.perms import refuse

log = logging.getLogger("zeroai.tools.games")

_MAX_PROJECTS = 60
_GEN_TOKENS = 16_000
_GEN_TIMEOUT = 300
_running: set[int] = set()  # one AI build per server at a time

GAME_SYSTEM = """You are an expert HTML5 game developer. Write ONE complete, polished, bug-free browser game as a single self-contained HTML file.

Hard requirements:
- Output ONLY the HTML document, starting with <!DOCTYPE html> and ending with </html>. No markdown fences, no commentary.
- Everything inline (CSS in <style>, JS in <script>). NO external resources of any kind: no CDNs, no fonts, no images/audio URLs, no fetch/XHR/WebSocket. Draw with canvas, CSS, inline SVG, or emoji. Sound only via the Web Audio API (start it after the first user gesture).
- Works on desktop AND phones: keyboard + mouse + touch controls, responsive layout that fits the window (handle resize and devicePixelRatio), no page scrolling while playing.
- Has a title/start screen with short how-to-play text, a visible score, game over with restart, and pause on P/Escape where it makes sense. Save the best score in localStorage inside try/catch.
- Game loop with requestAnimationFrame and delta time (frame-rate independent). Difficulty ramps up over time.
- Never use alert(), confirm(), prompt(), eval(), or document.write().
- "use strict"; no undefined variables; test every code path in your head before answering. Make it look good: a cohesive color palette, smooth animations, juicy feedback (particles, screen shake, tweened UI)."""

PAGE_SYSTEM = """You are an expert front-end developer and designer. Write ONE complete, polished, self-contained HTML page (a web page, tool, dashboard, quiz, calculator, card, landing page… whatever is asked).

Hard requirements:
- Output ONLY the HTML document, starting with <!DOCTYPE html> and ending with </html>. No markdown fences, no commentary.
- Everything inline (CSS in <style>, JS in <script> if needed). NO external resources: no CDNs, no web fonts, no remote images, no fetch/XHR. Use system fonts, CSS, inline SVG, emoji.
- Responsive (looks great from 360px phones to desktops), accessible (semantic HTML, labels, contrast), supports dark mode via prefers-color-scheme unless a palette is requested.
- Never use alert(), confirm(), prompt(), eval(), or document.write(). Store state in localStorage inside try/catch if useful."""

EDIT_SYSTEM = """You are editing an existing single-file HTML project. Apply the requested change carefully, keep everything else working, and keep ALL the original requirements (self-contained, no external resources, mobile + desktop controls).
Output ONLY the full updated HTML document from <!DOCTYPE html> to </html> — never a diff, never partial code, no markdown fences."""

_EXTERNAL_TAGS = re.compile(
    r"<script\b[^>]*\bsrc\s*=\s*[\"']?(?:https?:)?//[^>]*>\s*</script>|<link\b[^>]*\bhref\s*=\s*[\"']?(?:https?:)?//[^>]*>",
    re.IGNORECASE,
)


def extract_html(text: str) -> str | None:
    """Pull the HTML document out of a model reply (tolerates fences / chatter)."""
    if not text:
        return None
    m = re.search(r"<!DOCTYPE html[\s\S]*?</html\s*>", text, re.IGNORECASE) or re.search(
        r"<html[\s\S]*?</html\s*>", text, re.IGNORECASE
    )
    if not m:
        return None
    doc = m.group(0)
    return doc if doc.lower().startswith("<!doctype") else "<!DOCTYPE html>\n" + doc


def harden(doc: str) -> str:
    """Strip remote <script src>/<link href> and force a no-network Content-Security-Policy."""
    doc = _EXTERNAL_TAGS.sub("", doc)
    doc = re.sub(r"<meta[^>]+http-equiv\s*=\s*[\"']?content-security-policy[^>]*>", "", doc, flags=re.IGNORECASE)
    meta = f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
    if re.search(r"<head[^>]*>", doc, re.IGNORECASE):
        return re.sub(r"(<head[^>]*>)", r"\1\n" + meta, doc, count=1, flags=re.IGNORECASE)
    return re.sub(r"(<html[^>]*>)", r"\1\n<head>" + meta + "</head>", doc, count=1, flags=re.IGNORECASE)


def _filename(name: str, version: int) -> str:
    return f"{slugify(name)}-v{version}.html"


async def _post(channel: Any, project: dict[str, Any], html_doc: str, version: int, *, note: str = "", mention: str = "") -> int | None:
    if channel is None or not hasattr(channel, "send"):
        return None
    kind = "🎮" if project.get("kind", "game") == "game" else "🌐"
    title = project.get("title") or project.get("name")
    text = f"{mention + ' ' if mention else ''}{kind} **{title}** v{version} — download and open it in any browser (works on phones too)."
    if note:
        text += f"\n> {note[:300]}"
    try:
        msg = await channel.send(
            text[:2000],
            file=discord.File(io.BytesIO(html_doc.encode("utf-8")), filename=_filename(project["name"], version)),
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )
        return msg.id
    except discord.HTTPException as exc:
        log.warning("could not post html project: %s", exc)
        return None


async def _model_for(guild_id: int) -> str | None:
    bot = get_bot()
    client = getattr(bot, "_openrouter", None)
    if client is None:
        return None
    custom = (await db.a_get_setting(guild_id, "game_model") or "").strip()
    return custom or await client.model_for_guild(guild_id)


async def _ai_build(
    *,
    guild: discord.Guild,
    channel: Any,
    requester: discord.Member,
    kind: str,
    name: str,
    title: str,
    prompt: str,
    system: str,
    messages: list[dict[str, Any]] | str,
    note: str,
) -> None:
    """Background job: generate → validate → harden → save → post."""
    client = getattr(get_bot(), "_openrouter", None)
    try:
        model = await _model_for(guild.id)
        if client is None or model is None:
            await channel.send("⚠️ the AI client isn't ready yet — try again in a moment")
            return
        text, err = await client.generate(
            system,
            messages,
            model=model,
            guild_id=guild.id,
            max_tokens=_GEN_TOKENS,
            kind=f"html_{kind}",
            timeout=_GEN_TIMEOUT,
            temperature=0.6,
            clean=False,
        )
        doc = extract_html(text) if not err else None
        if doc is None:
            reason = err or (
                "the model's answer didn't contain a complete HTML file (it probably ran out of output room) — "
                "try a simpler request, or set a stronger model with `set_setting game_model=...`"
            )
            await channel.send(f"{requester.mention} ⚠️ couldn't build **{title}**: {reason}"[:2000])
            return
        doc = harden(doc)
        saved = await db.a_save_html_project(
            guild_id=guild.id,
            kind=kind,
            name=name,
            title=title,
            prompt=prompt,
            source=f"ai:{model}",
            html=doc,
            created_by=requester.id,
            note=note,
        )
        project = {"name": name, "title": title, "kind": kind}
        await _post(channel, project, doc, saved["version"], note=note, mention=requester.mention)
    except Exception:
        log.exception("html build failed")
        try:
            await channel.send(f"⚠️ building **{title}** crashed — check the bot logs")
        except discord.HTTPException:
            pass
    finally:
        _running.discard(guild.id)


async def _preflight(guild: discord.Guild, current_channel: Any) -> str | None:
    if messageable(current_channel) is None:
        return "run this in a text channel (the file is posted there)"
    if guild.id in _running:
        return "already building something for this server — wait for it to finish"
    blocked, budget, spent = await over_budget(guild.id)
    if blocked:
        return f"monthly AI budget reached (${spent:.2f} of ${budget:.2f})"
    return None


def _unique_name(raw: str | None, title: str) -> str:
    return slugify(raw or title)[:40]


async def create_html_game(
    guild: discord.Guild,
    prompt: str | None = None,
    template: str | None = None,
    title: str | None = None,
    name: str | None = None,
    accent: str | None = None,
    background: str | None = None,
    difficulty: str | None = "normal",
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Make a browser game as a single HTML file.

    template=snake|pong|… → instant & free. Otherwise describe the game in `prompt` and the AI
    builds it in the background (1–3 minutes) and posts it here.
    """
    if requester is None:
        return refuse("internal: missing requester")
    if await db.a_count_html_projects(guild.id) >= _MAX_PROJECTS:
        return refuse(f"this server has {_MAX_PROJECTS} saved projects — delete_html_game some first")

    tpl = (template or "").strip().lower().replace(" ", "").replace("-", "")
    aliases = {"tictactoe": "tictactoe", "ttt": "tictactoe", "flappybird": "flappy", "mines": "minesweeper", "cookie": "clicker"}
    tpl = aliases.get(tpl, tpl)
    if tpl:
        if tpl not in GAMES:
            return refuse(f"unknown template — pick one of: {', '.join(GAMES)} (or describe a custom game in prompt)")
        game_title = (title or GAMES[tpl]["name"]).strip()[:60]
        doc = render_template(tpl, title=game_title, accent=accent, background=background, difficulty=difficulty)
        pname = _unique_name(name, game_title)
        saved = await db.a_save_html_project(
            guild_id=guild.id,
            kind="game",
            name=pname,
            title=game_title,
            prompt=f"template {tpl}",
            source=f"template:{tpl}",
            html=doc,
            created_by=requester.id,
            note="from template",
        )
        msg_id = await _post(current_channel, {"name": pname, "title": game_title, "kind": "game"}, doc, saved["version"])
        if msg_id is None:
            return refuse("couldn't upload the file here (need Attach Files)")
        return result_json(
            True, action="create_html_game", name=pname, version=saved["version"], template=tpl, posted_file=True, cost="free"
        )

    idea = (prompt or "").strip()
    if not idea:
        return refuse(f"describe the game in prompt, or use template=one of {', '.join(GAMES)}")
    err = await _preflight(guild, current_channel)
    if err:
        return refuse(err)
    game_title = (title or idea.split(".")[0])[:60].strip() or "Game"
    pname = _unique_name(name, game_title)
    if await db.a_get_html_project(guild.id, pname):
        pname = f"{pname}-{await db.a_count_html_projects(guild.id) + 1}"
    _running.add(guild.id)
    spawn_background(
        _ai_build(
            guild=guild,
            channel=current_channel,
            requester=requester,
            kind="game",
            name=pname,
            title=game_title,
            prompt=idea,
            system=GAME_SYSTEM,
            messages=f"Game title: {game_title}\nMake this game:\n{idea}",
            note="",
        ),
        name=f"zeroai-game-{guild.id}",
    )
    return result_json(
        True,
        action="create_html_game",
        name=pname,
        started_in_background=True,
        hint="building now (usually 1-3 minutes) — I'll post the .html file in this channel when it's ready",
    )


async def create_html_page(
    guild: discord.Guild,
    prompt: str | None = None,
    title: str | None = None,
    name: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """AI-build any single-file web page / mini app / tool (rules page, calculator, quiz, card…)."""
    if requester is None:
        return refuse("internal: missing requester")
    idea = (prompt or "").strip()
    if not idea:
        return refuse("describe the page in prompt")
    if await db.a_count_html_projects(guild.id) >= _MAX_PROJECTS:
        return refuse(f"this server has {_MAX_PROJECTS} saved projects — delete some first")
    err = await _preflight(guild, current_channel)
    if err:
        return refuse(err)
    page_title = (title or idea.split(".")[0])[:60].strip() or "Page"
    pname = _unique_name(name, page_title)
    if await db.a_get_html_project(guild.id, pname):
        pname = f"{pname}-{await db.a_count_html_projects(guild.id) + 1}"
    _running.add(guild.id)
    spawn_background(
        _ai_build(
            guild=guild,
            channel=current_channel,
            requester=requester,
            kind="page",
            name=pname,
            title=page_title,
            prompt=idea,
            system=PAGE_SYSTEM,
            messages=f"Title: {page_title}\nServer: {guild.name}\nBuild this:\n{idea}",
            note="",
        ),
        name=f"zeroai-page-{guild.id}",
    )
    return result_json(
        True, action="create_html_page", name=pname, started_in_background=True,
        hint="building now — I'll post the .html file here when it's ready",
    )


async def edit_html_game(
    guild: discord.Guild,
    game: str | None = None,
    change: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Change an existing game/page in plain English ("make it faster", "add a boss", "pink theme")."""
    if requester is None:
        return refuse("internal: missing requester")
    project = await db.a_get_html_project(guild.id, game or "")
    if project is None:
        return refuse("game/page not found (see list_html_games)")
    what = (change or "").strip()
    if not what:
        return refuse("describe the change")
    if len(project["html"]) > 120_000:
        return refuse("that file is too big to edit with the AI")
    err = await _preflight(guild, current_channel)
    if err:
        return refuse(err)
    _running.add(guild.id)
    messages = [
        {"role": "user", "content": f"Current file ({project['title']}):\n\n{project['html']}"},
        {"role": "user", "content": f"Change requested: {what}\n\nReturn the complete updated HTML file."},
    ]
    spawn_background(
        _ai_build(
            guild=guild,
            channel=current_channel,
            requester=requester,
            kind=project["kind"],
            name=project["name"],
            title=project["title"],
            prompt=project["prompt"],
            system=EDIT_SYSTEM,
            messages=messages,
            note=what,
        ),
        name=f"zeroai-edit-{guild.id}",
    )
    return result_json(
        True, action="edit_html_game", name=project["name"], from_version=project["version"], started_in_background=True,
        hint="editing now — the new version will be posted here",
    )


async def list_html_games(guild: discord.Guild, **_: Any) -> str:
    rows = await db.a_list_html_projects(guild.id)
    out = [
        {
            "id": r["id"],
            "name": r["name"],
            "title": r["title"],
            "kind": r["kind"],
            "version": r["version"],
            "source": r["source"],
            "kb": round(int(r["size"]) / 1024, 1),
        }
        for r in rows
    ]
    return result_json(True, action="list_html_games", count=len(out), projects=out)


async def list_game_templates(guild: discord.Guild, **_: Any) -> str:
    return result_json(
        True,
        action="list_game_templates",
        templates={k: v["help"].split("\n")[0] for k, v in GAMES.items()},
        options="title, accent color, background color, difficulty (easy/normal/hard/insane)",
    )


async def post_html_game(
    guild: discord.Guild,
    game: str | None = None,
    version: int | str | None = None,
    channel: str | None = None,
    *,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Re-post a saved game/page file (latest version, or a specific one)."""
    from zeroai.utils.resolve import resolve_channel

    project = await db.a_get_html_project(guild.id, game or "")
    if project is None:
        return refuse("game/page not found (see list_html_games)")
    doc, ver = project["html"], int(project["version"])
    if version not in (None, ""):
        try:
            want = int(str(version).lstrip("v"))
        except ValueError:
            return refuse("version must be a number")
        hit = next((v for v in await db.a_html_project_versions(project["id"]) if int(v["version"]) == want), None)
        if hit is None:
            return refuse("that version isn't kept anymore (the last 6 are)")
        doc, ver = hit["html"], want
    target = messageable(resolve_channel(guild, channel, fallback=current_channel))
    if await _post(target, project, doc, ver) is None:
        return refuse("couldn't post the file there (need Send Messages + Attach Files)")
    return result_json(True, action="post_html_game", name=project["name"], version=ver)


async def revert_html_game(
    guild: discord.Guild,
    game: str | None = None,
    version: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Make an older version current again (saved as a new version)."""
    project = await db.a_get_html_project(guild.id, game or "")
    if project is None:
        return refuse("game/page not found")
    versions = await db.a_html_project_versions(project["id"])
    if version in (None, ""):
        older = [v for v in versions if int(v["version"]) < int(project["version"])]
        if not older:
            return refuse("no older version to revert to")
        target = older[0]
    else:
        try:
            want = int(str(version).lstrip("v"))
        except ValueError:
            return refuse("version must be a number")
        target = next((v for v in versions if int(v["version"]) == want), None)
        if target is None:
            return refuse("that version isn't kept anymore")
    saved = await db.a_save_html_project(
        guild_id=guild.id,
        kind=project["kind"],
        name=project["name"],
        title=project["title"],
        prompt=project["prompt"],
        source=project["source"],
        html=target["html"],
        created_by=getattr(requester, "id", 0),
        note=f"revert to v{target['version']}",
    )
    await _post(current_channel, project, target["html"], saved["version"], note=f"reverted to v{target['version']}")
    return result_json(True, action="revert_html_game", name=project["name"], version=saved["version"])


async def delete_html_game(guild: discord.Guild, game: str | None = None, **_: Any) -> str:
    project = await db.a_get_html_project(guild.id, game or "")
    if project is None:
        return refuse("game/page not found")
    await db.a_delete_html_project(guild.id, int(project["id"]))
    return result_json(True, action="delete_html_game", name=project["name"])
