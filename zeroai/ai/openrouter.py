"""OpenRouter chat-completions HTTP client (retries, fallback routing, usage accounting).

The tool-calling loop lives in zeroai.ai.agent; this module only talks HTTP.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from typing import Any

import aiohttp

from zeroai.ai.context import estimate_cost, refresh_models
from zeroai.core.config import (
    OPENROUTER_API_BASE,
    OPENROUTER_MAX_RETRIES,
    OPENROUTER_MAX_TOKENS,
    OPENROUTER_REFERER,
    OPENROUTER_RETRY_BASE,
    OPENROUTER_TIMEOUT_SECONDS,
    OPENROUTER_TITLE,
    OPENROUTER_URL,
    Config,
)
from zeroai.storage.db import db
from zeroai.utils.text import clean_model_text

log = logging.getLogger("zeroai.openrouter")


class OpenRouterError(RuntimeError):
    """Non-retryable OpenRouter failure (bad request, auth, no credits, …)."""


def content_text(content: Any) -> str:
    """Some providers return content as a list of parts instead of a string."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text") or part.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return str(content)


def message_text(message: dict[str, Any]) -> str:
    """Visible reply text. Never falls back to reasoning (private chain of thought)."""
    return content_text(message.get("content")) or content_text(message.get("refusal"))


def system_message(text: str, *, cache: bool = False) -> dict[str, Any]:
    if cache:
        # Anthropic / Gemini via OpenRouter only cache blocks that are explicitly marked
        return {
            "role": "system",
            "content": [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}],
        }
    return {"role": "system", "content": text}


def needs_cache_markers(model: str) -> bool:
    # DeepSeek / OpenAI / Grok cache prompts automatically; only these need explicit markers
    m = (model or "").lower()
    return m.startswith("anthropic/") or m.startswith("google/gemini")


def _flatten_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            out.append(msg)
            continue
        cloned = dict(msg)
        cloned["content"] = content_text(content)
        out.append(cloned)
    return out


class OpenRouterClient:
    """Thin aiohttp wrapper around OpenRouter's chat completions API."""

    def __init__(self, config: Config, session: aiohttp.ClientSession) -> None:
        self.config = config
        self.session = session

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.config.openrouter_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": OPENROUTER_REFERER,
            "X-Title": OPENROUTER_TITLE,
        }

    async def ensure_models(self) -> None:
        """Load (or refresh) the OpenRouter model list used for context sizing and costs."""
        await refresh_models(self.session)

    async def model_for_guild(self, guild_id: int) -> str:
        """Per-server model override (set_model tool) or the global default."""
        try:
            override = await db.a_get_setting(guild_id, "ai_model")
        except Exception:
            log.exception("could not read ai_model setting")
            override = None
        return (override or "").strip() or self.config.openrouter_model

    async def quick_complete(
        self,
        system: str,
        user: str,
        *,
        model: str | None = None,
        guild_id: int | None = None,
        max_tokens: int = 600,
        kind: str = "summary",
    ) -> str:
        """One plain (tool-less) completion; returns the text or "" on failure."""
        text, _err = await self.generate(
            system, user, model=model, guild_id=guild_id, max_tokens=max_tokens, kind=kind
        )
        return text

    async def generate(
        self,
        system: str,
        user: str | list[dict[str, Any]],
        *,
        model: str | None = None,
        guild_id: int | None = None,
        max_tokens: int = 600,
        kind: str = "generate",
        timeout: float | None = None,
        temperature: float | None = None,
        clean: bool = True,
    ) -> tuple[str, str | None]:
        """Tool-less completion → (text, error). `user` may be a full message list (multi-turn edits)."""
        messages = [system_message(system)]
        messages += [{"role": "user", "content": user}] if isinstance(user, str) else list(user)
        try:
            data = await self.complete(
                messages,
                with_tools=False,
                max_tokens=max_tokens,
                model=model,
                guild_id=guild_id,
                kind=kind,
                timeout=timeout,
                temperature=temperature,
            )
        except Exception as exc:
            log.warning("generate (%s) failed: %s", kind, exc)
            return "", str(exc)[:300]
        choice = (data.get("choices") or [None])[0] or {}
        text = message_text(choice.get("message") or {})
        if choice.get("finish_reason") == "length":
            log.warning("generate (%s) hit max_tokens=%s", kind, max_tokens)
        return (clean_model_text(text) if clean else text), None

    # ---------- media (images / video) ----------

    async def _api(
        self,
        method: str,
        path_or_url: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 60,
        raw: bool = False,
    ) -> tuple[int, Any]:
        """One authenticated request to the OpenRouter REST API → (status, json | bytes | text)."""
        url = path_or_url if path_or_url.startswith("http") else OPENROUTER_API_BASE + path_or_url
        if not url.startswith("https://openrouter.ai/"):
            # polling/content URLs come from the API response — never send our key anywhere else
            raise OpenRouterError(f"refusing to call non-OpenRouter URL {url[:80]}")
        async with self.session.request(
            method, url, headers=self._headers(), json=json_body, timeout=aiohttp.ClientTimeout(total=timeout)
        ) as resp:
            if raw and resp.status < 400:
                return resp.status, await resp.read()
            text = await resp.text()
            try:
                return resp.status, json.loads(text)
            except json.JSONDecodeError:
                return resp.status, text

    @staticmethod
    def _api_error(status: int, body: Any) -> str:
        if isinstance(body, dict):
            err = body.get("error")
            msg = err.get("message") if isinstance(err, dict) else err
            return f"HTTP {status}: {msg or body}"[:400]
        return f"HTTP {status}: {str(body)[:300]}"

    async def generate_image(
        self,
        prompt: str,
        *,
        model: str,
        guild_id: int | None = None,
        timeout: float = 120,
        aspect_ratio: str | None = None,
        quality: str | None = None,
        n: int = 1,
    ) -> tuple[list[bytes], str, str | None]:
        """Text → image(s) via POST /api/v1/images → (image bytes list, caption, error).

        Falls back to the older chat-completions `modalities` route for models the images
        endpoint doesn't serve.
        """
        import base64

        n = max(1, min(int(n), 4))
        if n > 1:
            # Many image models only make one image per request (e.g. MAI-Image Flash): fan out
            # n single-image calls in parallel instead — same price per image, works on every model.
            runs = await asyncio.gather(
                *(
                    self.generate_image(
                        prompt, model=model, guild_id=guild_id, timeout=timeout,
                        aspect_ratio=aspect_ratio, quality=quality, n=1,
                    )
                    for _ in range(n)
                )
            )
            images = [img for imgs, _, _ in runs for img in imgs]
            errors = [err for _, _, err in runs if err]
            if images:
                return images, "", None
            return [], "", errors[0] if errors else "the model returned no image"

        body: dict[str, Any] = {"model": model, "prompt": prompt, "n": 1}
        if aspect_ratio:
            body["aspect_ratio"] = aspect_ratio
        if quality:
            body["quality"] = quality
        try:
            status, data = await self._api("POST", "/images", json_body=body, timeout=timeout)
        except asyncio.TimeoutError:
            return [], "", f"image generation timed out after {int(timeout)}s"
        except (aiohttp.ClientError, OpenRouterError) as exc:
            return [], "", str(exc)[:300]
        if status < 400 and isinstance(data, dict):
            images = []
            for item in data.get("data") or []:
                try:
                    images.append(base64.b64decode(item.get("b64_json") or ""))
                except (ValueError, TypeError):
                    continue
            images = [b for b in images if b]
            if isinstance(data.get("usage"), dict):
                await self._record_usage(data["usage"], model, guild_id, "image")
            if images:
                return images, "", None
            return [], "", "the model returned no image"
        if status not in (400, 404, 405):
            return [], "", self._api_error(status, data)

        # Legacy route: chat completions with image output modality
        try:
            chat = await self.complete(
                [{"role": "user", "content": prompt}],
                with_tools=False,
                max_tokens=1500,
                model=model,
                guild_id=guild_id,
                kind="image",
                timeout=timeout,
                extra={"modalities": ["image", "text"]},
            )
        except Exception:
            return [], "", self._api_error(status, data)
        message = ((chat.get("choices") or [{}])[0] or {}).get("message") or {}
        images = []
        for img in message.get("images") or []:
            url = ((img or {}).get("image_url") or {}).get("url") or ""
            if url.startswith("data:") and "," in url:
                try:
                    images.append(base64.b64decode(url.split(",", 1)[1]))
                except (ValueError, TypeError):
                    continue
        if not images:
            return [], message_text(message), self._api_error(status, data)
        return images, message_text(message), None

    async def video_models(self) -> list[dict[str, Any]]:
        """GET /api/v1/videos/models (cached for an hour): durations, resolutions, pricing per model."""
        cached = getattr(self, "_video_models_cache", None)
        if cached and time.monotonic() - cached[0] < 3600:
            return cached[1]
        try:
            status, data = await self._api("GET", "/videos/models", timeout=20)
        except (aiohttp.ClientError, asyncio.TimeoutError, OpenRouterError):
            return []
        models = data.get("data") if status < 400 and isinstance(data, dict) else None
        if not isinstance(models, list):
            return []
        self._video_models_cache = (time.monotonic(), models)
        return models

    async def submit_video(self, body: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        """POST /api/v1/videos → (job, error). Jobs are async; poll with poll_video."""
        try:
            status, data = await self._api("POST", "/videos", json_body=body, timeout=60)
        except (aiohttp.ClientError, asyncio.TimeoutError, OpenRouterError) as exc:
            return None, str(exc)[:300]
        if status >= 400 or not isinstance(data, dict) or not data.get("id"):
            return None, self._api_error(status, data)
        return data, None

    async def poll_video(self, job: dict[str, Any]) -> dict[str, Any]:
        url = job.get("polling_url") or f"/videos/{job['id']}"
        if url.startswith("/api/v1"):
            url = "https://openrouter.ai" + url
        status, data = await self._api("GET", url, timeout=30)
        if status >= 400 or not isinstance(data, dict):
            return {**job, "status": "error", "error": self._api_error(status, data)}
        return data

    async def download_video(self, job_id: str, index: int = 0) -> tuple[bytes | None, str | None]:
        try:
            status, data = await self._api("GET", f"/videos/{job_id}/content?index={index}", timeout=180, raw=True)
        except (aiohttp.ClientError, asyncio.TimeoutError, OpenRouterError) as exc:
            return None, str(exc)[:300]
        if status >= 400 or not isinstance(data, (bytes, bytearray)):
            return None, self._api_error(status, data)
        return bytes(data), None

    async def record_media_cost(self, usage: dict[str, Any] | None, model: str, guild_id: int | None, kind: str) -> None:
        if isinstance(usage, dict) and usage.get("cost") is not None:
            await self._record_usage(usage, model, guild_id, kind)

    def _payload(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        with_tools: bool,
        max_tokens: int | None,
        model: str,
        tool_choice: str = "auto",
        temperature: float | None = None,
        extra: dict[str, Any] | None = None,
        effort: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens or OPENROUTER_MAX_TOKENS,
            "temperature": 0.2 if temperature is None else temperature,
            # Ask OpenRouter to report real cost + cached-token counts in `usage`
            "usage": {"include": True},
        }
        reasoning: dict[str, Any] = {"exclude": True}  # we never show chain-of-thought
        # "auto" = the agent picks low/medium/high per request (see ai/effort.py); medium otherwise
        level = effort or self.config.reasoning_effort
        if level == "auto":
            level = "medium"
        if level:
            reasoning["effort"] = level
        payload["reasoning"] = reasoning
        uses_claude = any(
            m.lower().startswith("anthropic/") for m in (model, self.config.fallback_model or "")
        )
        if temperature is None and level and uses_claude:
            # Claude rejects non-default temperature while extended thinking is on
            payload.pop("temperature", None)
        fallback = (self.config.fallback_model or "").strip()
        if fallback and fallback != model:
            # OpenRouter model fallback routing: tries each in order
            payload["models"] = [model, fallback]
        provider: dict[str, Any] = {}
        if self.config.provider_sort:
            provider["sort"] = self.config.provider_sort
        if provider:
            payload["provider"] = provider
        if with_tools and tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        if extra:
            payload.update(extra)
        return payload

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        with_tools: bool = True,
        max_tokens: int | None = None,
        model: str | None = None,
        guild_id: int | None = None,
        kind: str = "chat",
        tool_choice: str = "auto",
        timeout: float | None = None,
        temperature: float | None = None,
        extra: dict[str, Any] | None = None,
        effort: str | None = None,
    ) -> dict[str, Any]:
        use_model = (model or self.config.openrouter_model).strip()
        payload = self._payload(
            messages,
            tools=tools,
            with_tools=with_tools,
            max_tokens=max_tokens,
            model=use_model,
            tool_choice=tool_choice,
            temperature=temperature,
            extra=extra,
            effort=effort,
        )
        limit = float(timeout or OPENROUTER_TIMEOUT_SECONDS)
        timeout_cfg = aiohttp.ClientTimeout(total=limit, sock_connect=8)
        last_error: Exception | None = None
        flattened = False

        for attempt in range(OPENROUTER_MAX_RETRIES):
            t0 = time.perf_counter()
            try:
                async with self.session.post(
                    OPENROUTER_URL, headers=self._headers(), json=payload, timeout=timeout_cfg
                ) as resp:
                    body_text = await resp.text()
                    log.info(
                        "openrouter status=%s in %.2fs attempt=%s tools=%s",
                        resp.status,
                        time.perf_counter() - t0,
                        attempt + 1,
                        len(payload.get("tools") or []),
                    )
                    if resp.status == 429 or resp.status >= 500:
                        last_error = RuntimeError(f"OpenRouter HTTP {resp.status}: {body_text[:300]}")
                        await asyncio.sleep(self._backoff(attempt, resp.headers.get("Retry-After")))
                        continue
                    if resp.status >= 400:
                        if resp.status == 400 and not flattened:
                            # Some providers reject list-shaped content (cache markers) — retry flat once
                            flat = _flatten_messages(payload["messages"])
                            if flat != payload["messages"]:
                                payload["messages"] = flat
                                flattened = True
                                log.warning("openrouter 400; retrying with flattened content")
                                continue
                        log.error("openrouter error body: %s", body_text[:800])
                        raise OpenRouterError(f"OpenRouter HTTP {resp.status}: {body_text[:300]}")
                    try:
                        data = json.loads(body_text)
                    except json.JSONDecodeError as exc:
                        raise OpenRouterError(f"OpenRouter returned non-JSON: {body_text[:200]}") from exc
                    err = data.get("error")
                    if isinstance(err, dict):
                        code = int(err.get("code") or 0) if str(err.get("code") or "").isdigit() else 0
                        if code == 429 or code >= 500:
                            last_error = RuntimeError(f"OpenRouter error: {err.get('message')}")
                            await asyncio.sleep(self._backoff(attempt, None))
                            continue
                        raise OpenRouterError(f"OpenRouter error: {err.get('message') or err}"[:300])
                    if not (data.get("choices") or []):
                        last_error = RuntimeError(f"OpenRouter returned no choices: {body_text[:200]}")
                        await asyncio.sleep(self._backoff(attempt, None))
                        continue
                    usage = data.get("usage") or {}
                    if usage:
                        await self._record_usage(usage, str(data.get("model") or use_model), guild_id, kind)
                    return data
            except asyncio.TimeoutError as exc:
                last_error = exc
                log.warning("openrouter timed out after %ss — not retrying", limit)
                break
            except aiohttp.ClientError as exc:
                last_error = exc
                log.warning("openrouter network error (%s); retrying", exc)
                await asyncio.sleep(self._backoff(attempt, None))
        if isinstance(last_error, asyncio.TimeoutError):
            raise RuntimeError(f"OpenRouter timed out after {int(limit)}s") from last_error
        raise last_error or RuntimeError("OpenRouter request failed")

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None) -> float:
        """Exponential backoff with jitter (the old 0.8**attempt actually got *shorter*)."""
        if retry_after:
            try:
                return min(max(float(retry_after), 0.25), 10.0)
            except (TypeError, ValueError):
                pass
        return min(OPENROUTER_RETRY_BASE * (2**attempt) + random.uniform(0, 0.4), 8.0)

    async def _record_usage(self, usage: dict[str, Any], model: str, guild_id: int | None, kind: str) -> None:
        """Log + persist token usage / cost. Never raises (usage is best-effort)."""
        try:
            prompt = int(usage.get("prompt_tokens") or 0)
            completion = int(usage.get("completion_tokens") or 0)
            details = usage.get("prompt_tokens_details") or {}
            cached = int(details.get("cached_tokens") or 0) if isinstance(details, dict) else 0
            try:
                raw_cost = usage.get("cost")
                cost = float(raw_cost) if raw_cost is not None else 0.0
            except (TypeError, ValueError):
                cost = 0.0
            if cost <= 0:
                cost = estimate_cost(model, prompt, completion)
            log.info(
                "openrouter tokens prompt=%s (cached=%s) completion=%s cost=$%.6f kind=%s",
                prompt,
                cached,
                completion,
                cost,
                kind,
            )
            if guild_id:
                await db.a_add_usage(
                    guild_id=guild_id,
                    model=model,
                    prompt_tokens=prompt,
                    completion_tokens=completion,
                    cached_tokens=cached,
                    cost=cost,
                    kind=kind,
                )
                from zeroai.ai.budget import note_spend

                note_spend(guild_id, cost)
        except Exception:
            log.exception("failed to record usage")
