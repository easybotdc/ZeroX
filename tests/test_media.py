"""Image & video generation tools against a fake OpenRouter client (no network)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from zeroai.core.config import DEFAULT_IMAGE_MODEL, DEFAULT_VIDEO_MODEL
from zeroai.storage.db import BotDB
from zeroai.tools.creative import images, videos


class Chan:
    id = 5

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(self, content: Any = None, **kw: Any) -> Any:
        self.sent.append({"content": content, **kw})
        return SimpleNamespace(id=len(self.sent))


class FakeOR:
    def __init__(self) -> None:
        self.submitted: list[dict[str, Any]] = []
        self.polls = 0

    async def video_models(self) -> list[dict[str, Any]]:
        return [
            {"id": DEFAULT_VIDEO_MODEL, "supported_durations": list(range(3, 16)), "supported_resolutions": ["720p", "1080p", "4K", "360p"],
             "supported_aspect_ratios": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]},
            {"id": "other/video-model", "supported_durations": [4, 6, 8], "supported_resolutions": ["720p", "1080p"],
             "supported_aspect_ratios": ["16:9"]},
        ]

    async def submit_video(self, body: dict[str, Any]) -> tuple[dict[str, Any], None]:
        self.submitted.append(body)
        return {"id": "job-1", "status": "pending", "polling_url": "https://openrouter.ai/api/v1/videos/job-1"}, None

    async def poll_video(self, job: dict[str, Any]) -> dict[str, Any]:
        self.polls += 1
        return {**job, "status": "completed" if self.polls >= 2 else "in_progress", "usage": {"cost": 0.4}}

    async def download_video(self, job_id: str, index: int = 0) -> tuple[bytes, None]:
        return b"\x00\x00\x00\x18ftypmp42" + b"0" * 100, None

    async def record_media_cost(self, *a: Any) -> None:
        pass

    async def generate_image(self, prompt: str, **kw: Any) -> tuple[list[bytes], str, None]:
        self.image_kw = kw
        return [b"\x89PNG fake"] * kw.get("n", 1), "", None


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[FakeOR, BotDB]:
    d = BotDB(tmp_path / "m.db")
    d.open()
    fake = FakeOR()
    bot = SimpleNamespace(_openrouter=fake)
    for mod in (videos, images):
        monkeypatch.setattr(mod, "db", d)
        monkeypatch.setattr(mod, "get_bot", lambda: bot)
        monkeypatch.setattr(mod, "messageable", lambda ch: ch)  # fake channels aren't discord classes

    async def not_over(gid: int) -> tuple[bool, None, float]:
        return False, None, 0.0

    monkeypatch.setattr(videos, "over_budget", not_over)
    monkeypatch.setattr(images, "over_budget", not_over)
    monkeypatch.setattr(videos, "_POLL_EVERY", 0)
    monkeypatch.setattr(videos, "_running", {})
    monkeypatch.setattr(images, "_running", set())
    spawned: list[Any] = []
    monkeypatch.setattr(videos, "spawn_background", lambda coro, name: spawned.append(coro))
    monkeypatch.setattr(images, "spawn_background", lambda coro, name: spawned.append(coro))
    fake.spawned = spawned
    yield fake, d
    for coro in spawned:
        coro.close()  # jobs a test didn't run
    d.close()


GUILD = SimpleNamespace(id=1, name="g", filesize_limit=10 * 1024 * 1024)
REQ = SimpleNamespace(id=2, mention="<@2>")


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_video_defaults_and_snapping(env: tuple[FakeOR, BotDB]) -> None:
    fake, _d = env
    res = json.loads(_run(videos.generate_video(GUILD, prompt="a fox in snow", duration=3, requester=REQ, current_channel=Chan())))
    assert res["ok"] and res["model"] == DEFAULT_VIDEO_MODEL == "google/gemini-omni-1.2-flash"
    body = fake.submitted[-1]
    # Omni 1.2 Flash offers 720p and 3 s clips directly
    assert body["resolution"] == "720p" and body["duration"] == 3


def test_duration_cap_and_env_override(env: tuple[FakeOR, BotDB], monkeypatch: pytest.MonkeyPatch) -> None:
    fake, d = env
    d.set_setting(1, "video_max_seconds", "12")
    _run(videos.generate_video(GUILD, prompt="timelapse", duration=60, requester=REQ, current_channel=Chan()))
    assert fake.submitted[-1]["duration"] == 12
    bot = SimpleNamespace(_openrouter=fake, config=SimpleNamespace(video_model="other/video-model", image_model="x/img"))
    monkeypatch.setattr(videos, "get_bot", lambda: bot)
    monkeypatch.setattr(images, "get_bot", lambda: bot)
    res = json.loads(_run(videos.generate_video(GUILD, prompt="x", resolution="4k", requester=REQ, current_channel=Chan())))
    assert res["model"] == "other/video-model" and fake.submitted[-1]["resolution"] == "1080p"
    img = json.loads(_run(images.generate_image(GUILD, prompt="x", requester=REQ, current_channel=Chan())))
    assert img["model"] == "x/img"


def test_video_job_posts_mp4(env: tuple[FakeOR, BotDB]) -> None:
    fake, _d = env
    ch = Chan()
    _run(videos.generate_video(GUILD, prompt="waves", requester=REQ, current_channel=ch))
    _run(fake.spawned[-1])
    assert ch.sent[-1]["file"].filename == "zeroai-video.mp4"
    assert "$0.40" in ch.sent[-1]["content"]


def test_daily_limit(env: tuple[FakeOR, BotDB]) -> None:
    _fake, d = env
    d.set_setting(1, "video_daily_limit", "1")
    ok = json.loads(_run(videos.generate_video(GUILD, prompt="a", requester=REQ, current_channel=Chan())))
    blocked = json.loads(_run(videos.generate_video(GUILD, prompt="b", requester=REQ, current_channel=Chan())))
    assert ok["ok"] and not blocked["ok"] and "daily video limit" in blocked["error"]


def test_oversized_video_is_reported(env: tuple[FakeOR, BotDB]) -> None:
    fake, _d = env
    ch = Chan()
    small = SimpleNamespace(id=1, name="g", filesize_limit=10)
    _run(videos.generate_video(small, prompt="x", requester=REQ, current_channel=ch))
    _run(fake.spawned[-1])
    assert "upload limit" in ch.sent[-1]["content"] and "file" not in ch.sent[-1]


def test_image_defaults(env: tuple[FakeOR, BotDB]) -> None:
    fake, _d = env
    ch = Chan()
    res = json.loads(_run(images.generate_image(GUILD, prompt="a red fox logo", count=2, aspect_ratio="16:9", requester=REQ, current_channel=ch)))
    assert res["model"] == DEFAULT_IMAGE_MODEL
    _run(fake.spawned[-1])
    assert len(ch.sent[-1]["files"]) == 2 and fake.image_kw["aspect_ratio"] == "16:9"
    bad = json.loads(_run(images.generate_image(GUILD, prompt="x", aspect_ratio="7:3", requester=REQ, current_channel=ch)))
    assert not bad["ok"]


def test_multi_image_fans_out_single_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Models like MAI-Image Flash make one image per request; n>1 must become n parallel n=1 calls."""
    from zeroai.ai.openrouter import OpenRouterClient

    calls: list[dict[str, Any]] = []

    async def fake_api(self: Any, method: str, path: str, json_body: Any = None, timeout: Any = None) -> Any:
        calls.append(json_body)
        import base64

        return 200, {"data": [{"b64_json": base64.b64encode(b"img").decode()}]}

    monkeypatch.setattr(OpenRouterClient, "_api", fake_api)
    client = OpenRouterClient(SimpleNamespace(), None)  # type: ignore[arg-type]
    imgs, _, err = _run(client.generate_image("fox", model="microsoft/mai-image-2.7-flash", n=3))
    assert err is None and len(imgs) == 3 and [c["n"] for c in calls] == [1, 1, 1]
