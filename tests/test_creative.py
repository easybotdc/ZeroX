"""Game maker, leveling math, blueprints, and new keyword routes."""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from zeroai.tools.community.leveling import level_from_xp, total_xp_for, xp_for_next
from zeroai.tools.creative import games
from zeroai.tools.creative.game_templates import GAMES, render_template
from zeroai.tools.guild.blueprints import _PERMS, BLUEPRINTS
from zeroai.tools.registry.selection import select_schemas


@pytest.mark.parametrize("name", list(GAMES))
def test_templates_render_completely(name: str, tmp_path: Path) -> None:
    doc = render_template(name, title="My <b>Game</b>", accent="pink", background="#000", difficulty="hard")
    assert doc.startswith("<!DOCTYPE html>") and doc.rstrip().endswith("</html>")
    assert not re.findall(r"__[A-Z]+__", doc), "unreplaced placeholder"
    assert "Content-Security-Policy" in doc
    assert "My &lt;b&gt;Game&lt;/b&gt;" in doc  # title is HTML-escaped
    if shutil.which("node"):
        js = re.search(r"<script>(.*)</script>", doc, re.S).group(1)
        f = tmp_path / f"{name}.js"
        f.write_text(js, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_bad_colors_fall_back() -> None:
    doc = render_template("snake", accent="red;}</style><script>alert(1)</script>")
    assert "alert(1)" not in doc


def test_extract_and_harden() -> None:
    reply = "Sure!\n```html\n<!DOCTYPE html><html><head><title>x</title>" \
        '<script src="https://cdn.evil/x.js"></script><link rel="stylesheet" href="//fonts.x/y.css"></head>' \
        "<body><script>1</script></body></html>\n```\nenjoy"
    doc = games.extract_html(reply)
    assert doc and doc.startswith("<!DOCTYPE html>") and doc.endswith("</html>")
    hard = games.harden(doc)
    assert "cdn.evil" not in hard and "fonts.x" not in hard
    assert hard.count("Content-Security-Policy") == 1
    assert games.extract_html("no html here") is None
    assert games.extract_html("<!DOCTYPE html><html><body>cut off") is None  # truncated output


class _Chan:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(self, content: Any = None, **kw: Any) -> Any:
        self.sent.append({"content": content, **kw})
        return SimpleNamespace(id=len(self.sent))


def test_ai_build_posts_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from zeroai.storage.db import BotDB

    d = BotDB(tmp_path / "g.db")
    d.open()
    monkeypatch.setattr(games, "db", d)

    class FakeClient:
        async def model_for_guild(self, gid: int) -> str:
            return "x/y"

        async def generate(self, *a: Any, **k: Any) -> tuple[str, None]:
            return "<!DOCTYPE html><html><head></head><body>game</body></html>", None

    monkeypatch.setattr(games, "get_bot", lambda: SimpleNamespace(_openrouter=FakeClient()))
    ch = _Chan()
    guild = SimpleNamespace(id=1, name="g")
    req = SimpleNamespace(id=2, mention="<@2>")
    asyncio.run(
        games._ai_build(
            guild=guild, channel=ch, requester=req, kind="game", name="space", title="Space",
            prompt="space shooter", system="s", messages="m", note="",
        )
    )
    assert ch.sent and ch.sent[-1]["file"].filename == "space-v1.html"
    saved = d.get_html_project(1, "space")
    assert saved["version"] == 1 and "Content-Security-Policy" in saved["html"]
    d.close()


def test_level_curve() -> None:
    assert xp_for_next(0) == 100 and xp_for_next(1) == 155
    for lvl in range(0, 30):
        assert level_from_xp(total_xp_for(lvl)) == lvl
        assert level_from_xp(total_xp_for(lvl + 1) - 1) == lvl


def test_blueprints_are_well_formed() -> None:
    for name, bp in BLUEPRINTS.items():
        assert bp["roles"] and bp["categories"], name
        for _n, _c, kind in bp["roles"]:
            assert kind in _PERMS
        for chans in bp["categories"].values():
            for _n, ctype, flag in chans:
                assert ctype in {"text", "voice", "news", "forum", "stage"}
                assert flag in {"", "staff", "readonly"}


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("make me a snake game", "create_html_game"),
        ("build a tower defense game with upgrades", "create_html_game"),
        ("make a webpage with our rules", "create_html_page"),
        ("draw a logo of a fox", "generate_image"),
        ("scan general for toxic stuff", "ai_scan_messages"),
        ("turn on leveling", "setup_leveling"),
        ("set up modmail in #staff-mail", "setup_modmail"),
        ("set up the server as a gaming server", "setup_server_blueprint"),
        ("who invited bob", "get_invite_stats"),
        ("make a ticket panel", "create_ticket_panel"),
        ("join to create voice please", "setup_join_to_create"),
    ],
)
def test_new_keywords(text: str, tool: str) -> None:
    assert tool in {s["function"]["name"] for s in select_schemas(text)}
