"""Thin client for the local Ollama server.

Why a hand-written client (not the ``ollama`` package)?
* Two flavours are needed: **sync** for the Celery worker and **async** for
  FastAPI, sharing the same request/response shapes.
* Only three endpoints are used: ``/api/chat``, ``/api/tags`` and a warm-up call.

Latency rules (see the upgrade plan, "Latency first"):
* ``keep_alive=-1`` on every call keeps the model loaded in RAM, so no request
  pays the multi-second model-load cost.
* ``warm_up()`` loads the model once at start-up.
* Streaming is used for answers so speech can start on the first sentence.
* Every call (warm-up included) sends the same ``num_ctx``. Ollama reloads a
  model whenever the context size changes, so a mismatch would silently cost a
  full model load on the next request.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

Message = dict[str, Any]


class OllamaError(RuntimeError):
    """Raised when Ollama is unreachable or returns an error."""


def keep_alive_value() -> int | str:
    """Ollama accepts a number (seconds; -1 = keep loaded forever) or a duration like "30m"."""
    raw = str(settings.OLLAMA_KEEP_ALIVE).strip()
    try:
        return int(raw)
    except ValueError:
        return raw


def _encode_images(images: list[bytes] | None) -> list[str] | None:
    if not images:
        return None
    return [base64.b64encode(img).decode("ascii") for img in images]


def build_chat_payload(
    model: str,
    messages: list[Message],
    *,
    stream: bool,
    json_schema: dict[str, Any] | None = None,
    temperature: float = 0.1,
    num_ctx: int | None = None,
    num_predict: int | None = None,
) -> dict[str, Any]:
    """Build the JSON body for ``POST /api/chat`` (pure; unit-testable)."""
    options: dict[str, Any] = {"temperature": temperature}
    if num_ctx:
        options["num_ctx"] = num_ctx
    if num_predict:
        options["num_predict"] = num_predict  # per request; does not reload the model
    options.update(_runner_options())
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "keep_alive": keep_alive_value(),
        "options": options,
    }
    if json_schema is not None:
        # Ollama "structured outputs": the reply is forced to match this schema.
        payload["format"] = json_schema
    return payload


def warm_up_payload(model: str) -> dict[str, Any]:
    """Empty chat that loads *model* with the same context size real calls use."""
    return {
        "model": model,
        "messages": [],
        "keep_alive": keep_alive_value(),
        "options": {"num_ctx": settings.OLLAMA_NUM_CTX, **_runner_options()},
    }


def _runner_options() -> dict[str, Any]:
    """Options that must be identical on every call (a change makes Ollama reload the model)."""
    return {"num_thread": settings.OLLAMA_NUM_THREAD} if settings.OLLAMA_NUM_THREAD > 0 else {}


def user_message(text: str, images: list[bytes] | None = None) -> Message:
    msg: Message = {"role": "user", "content": text}
    encoded = _encode_images(images)
    if encoded:
        msg["images"] = encoded
    return msg


# --------------------------------------------------------------------------- #
# Sync client (Celery worker)
# --------------------------------------------------------------------------- #
class OllamaClient:
    """Synchronous client used inside Celery tasks."""

    def __init__(self, base_url: str | None = None, timeout: float | None = None) -> None:
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.timeout = timeout or settings.OLLAMA_TIMEOUT_SECONDS

    def chat(
        self,
        model: str,
        messages: list[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.1,
        num_ctx: int | None = None,
    ) -> str:
        """Return the full assistant reply as text (non-streaming)."""
        payload = build_chat_payload(
            model, messages, stream=False, json_schema=json_schema,
            temperature=temperature, num_ctx=num_ctx,
        )
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(f"{self.base_url}/api/chat", json=payload)
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama chat failed: {exc}") from exc
        return resp.json().get("message", {}).get("content", "")

    def chat_json(self, model: str, messages: list[Message], json_schema: dict[str, Any], **kw: Any) -> dict[str, Any]:
        """Chat with a forced JSON schema and parse the reply."""
        raw = self.chat(model, messages, json_schema=json_schema, **kw)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OllamaError(f"Model did not return valid JSON: {raw[:200]!r}") from exc

    def stream_chat(
        self,
        model: str,
        messages: list[Message],
        *,
        on_done: Callable[[dict[str, Any]], None] | None = None,
        **kw: Any,
    ) -> Iterator[str]:
        """Yield reply text pieces as the model produces them.

        *on_done* receives Ollama's final message, which carries the timings
        (``load_duration``, ``prompt_eval_count``/``_duration``, ``eval_count``/``_duration``).
        """
        payload = build_chat_payload(model, messages, stream=True, **kw)
        try:
            with httpx.Client(timeout=self.timeout) as client:
                with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        data = _parse_stream_data(line)
                        if data is None:
                            continue
                        piece = data.get("message", {}).get("content", "") or ""
                        if piece:
                            yield piece
                        if data.get("done") and on_done is not None:
                            on_done(data)
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama stream failed: {exc}") from exc

    def warm_up(self, model: str, *, raise_errors: bool = False) -> bool:
        """Load *model* into memory now (an empty chat loads it and keeps it loaded)."""
        payload = warm_up_payload(model)
        try:
            with httpx.Client(timeout=self.timeout) as client:
                client.post(f"{self.base_url}/api/chat", json=payload).raise_for_status()
            logger.info("ollama.warm_up.ok", extra={"model": model})
            return True
        except httpx.HTTPError as exc:
            if raise_errors:
                raise OllamaError(f"Could not load {model}: {exc}") from exc
            logger.warning("ollama.warm_up.failed", extra={"model": model, "error": str(exc)})
            return False


# --------------------------------------------------------------------------- #
# Async client (FastAPI)
# --------------------------------------------------------------------------- #
class AsyncOllamaClient:
    """Asynchronous client used by API endpoints."""

    def __init__(self, base_url: str | None = None, timeout: float | None = None) -> None:
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.timeout = timeout or settings.OLLAMA_TIMEOUT_SECONDS

    async def list_models(self) -> list[str]:
        """Names of models pulled into Ollama, e.g. ``["qwen3-vl:4b-instruct"]``."""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama is not reachable at {self.base_url}: {exc}") from exc
        return [m.get("name", "") for m in resp.json().get("models", [])]

    async def loaded_models(self) -> list[str]:
        """Models currently loaded in RAM (warm)."""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self.base_url}/api/ps")
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama is not reachable at {self.base_url}: {exc}") from exc
        return [m.get("name", "") for m in resp.json().get("models", [])]

    async def stream_chat(
        self,
        model: str,
        messages: list[Message],
        *,
        on_done: Callable[[dict[str, Any]], None] | None = None,
        **kw: Any,
    ) -> AsyncIterator[str]:
        payload = build_chat_payload(model, messages, stream=True, **kw)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        data = _parse_stream_data(line)
                        if data is None:
                            continue
                        piece = data.get("message", {}).get("content", "") or ""
                        if piece:
                            yield piece
                        if data.get("done") and on_done is not None:
                            on_done(data)
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama stream failed: {exc}") from exc

    async def warm_up(self, model: str) -> None:
        payload = warm_up_payload(model)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                (await client.post(f"{self.base_url}/api/chat", json=payload)).raise_for_status()
        except httpx.HTTPError as exc:
            raise OllamaError(f"Could not load {model}: {exc}") from exc


def _parse_stream_data(line: str) -> dict[str, Any] | None:
    """Parse one NDJSON line of a streaming chat reply (None for blank/garbled lines)."""
    if not line.strip():
        return None
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("error"):
        raise OllamaError(str(data["error"]))
    return data


def _parse_stream_line(line: str) -> str:
    """Extract the text piece from one NDJSON line of a streaming chat reply."""
    data = _parse_stream_data(line)
    if data is None:
        return ""
    return data.get("message", {}).get("content", "") or ""


def describe_timings(stats: dict[str, Any]) -> str:
    """Human-readable summary of Ollama's timing fields (durations are nanoseconds)."""
    def sec(key: str) -> float:
        return (stats.get(key) or 0) / 1e9

    prompt_n, gen_n = stats.get("prompt_eval_count") or 0, stats.get("eval_count") or 0
    prompt_s, gen_s = sec("prompt_eval_duration"), sec("eval_duration")
    rate = f" ({gen_n / gen_s:.1f} tokens/s)" if gen_s > 0 else ""
    return (
        f"model load {sec('load_duration'):.1f}s, "
        f"image+prompt {prompt_n} tokens in {prompt_s:.1f}s, "
        f"writing {gen_n} tokens in {gen_s:.1f}s{rate}"
    )
