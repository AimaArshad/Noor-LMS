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
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncIterator, Iterator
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
) -> dict[str, Any]:
    """Build the JSON body for ``POST /api/chat`` (pure; unit-testable)."""
    options: dict[str, Any] = {"temperature": temperature}
    if num_ctx:
        options["num_ctx"] = num_ctx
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

    def stream_chat(self, model: str, messages: list[Message], **kw: Any) -> Iterator[str]:
        """Yield reply text pieces as the model produces them."""
        payload = build_chat_payload(model, messages, stream=True, **kw)
        try:
            with httpx.Client(timeout=self.timeout) as client:
                with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        piece = _parse_stream_line(line)
                        if piece:
                            yield piece
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama stream failed: {exc}") from exc

    def warm_up(self, model: str) -> None:
        """Load *model* into memory now (an empty chat loads it and keeps it loaded)."""
        payload = {"model": model, "messages": [], "keep_alive": keep_alive_value()}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                client.post(f"{self.base_url}/api/chat", json=payload).raise_for_status()
            logger.info("ollama.warm_up.ok", extra={"model": model})
        except httpx.HTTPError as exc:
            logger.warning("ollama.warm_up.failed", extra={"model": model, "error": str(exc)})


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

    async def stream_chat(self, model: str, messages: list[Message], **kw: Any) -> AsyncIterator[str]:
        payload = build_chat_payload(model, messages, stream=True, **kw)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        piece = _parse_stream_line(line)
                        if piece:
                            yield piece
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama stream failed: {exc}") from exc

    async def warm_up(self, model: str) -> None:
        payload = {"model": model, "messages": [], "keep_alive": keep_alive_value()}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                (await client.post(f"{self.base_url}/api/chat", json=payload)).raise_for_status()
        except httpx.HTTPError as exc:
            raise OllamaError(f"Could not load {model}: {exc}") from exc


def _parse_stream_line(line: str) -> str:
    """Extract the text piece from one NDJSON line of a streaming chat reply."""
    if not line.strip():
        return ""
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return ""
    if data.get("error"):
        raise OllamaError(str(data["error"]))
    return data.get("message", {}).get("content", "") or ""
