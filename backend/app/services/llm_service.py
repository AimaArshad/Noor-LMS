"""LLM access for summaries and study Q&A.

Every LLM call in the app goes through this module (never call a provider
with httpx from a router).

Providers (all optional, tried in the order configured in settings):

* ``groq``     — OpenAI-compatible, free tier, very fast (default for Q&A).
* ``gemini``   — Google Gemini, free tier, 1M-token context (default for summaries).
* ``deepseek`` — OpenAI-compatible (DeepSeek API, or OpenRouter's free DeepSeek).
* ``ollama``   — local :class:`OllamaClient` (enable with ``OLLAMA_ENABLED``).

A provider without an API key is skipped. When one provider fails (quota,
timeout, outage) the next one is tried; only when all fail is
:class:`LLMUnavailableError` raised (mapped to HTTP 503 app-wide).

Budget: :func:`ensure_budget` / :func:`record_usage` keep a per-user daily
token counter in Redis (:class:`LlmBudgetExceededError` -> HTTP 429). Redis
being down never blocks a student: the check fails open.
"""

from __future__ import annotations

import logging
import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from app.core.config import settings
from app.services import llm_usage_service as usage

logger = logging.getLogger("educonnect.llm")

Task = Literal["summary", "chat"]


# ------------------------------------------------------------------ #
# Errors
# ------------------------------------------------------------------ #
class LLMError(Exception):
    """Base class for LLM errors."""


class LLMProviderError(LLMError):
    """One provider failed; the router moves on to the next one."""


class LLMUnavailableError(LLMError):
    """No configured provider could answer (HTTP 503)."""


class LlmBudgetExceededError(LLMError):
    """The user's daily token budget is used up (HTTP 429)."""


# ------------------------------------------------------------------ #
# Helpers
# ------------------------------------------------------------------ #
_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)


def strip_think(text: str) -> str:
    """Remove ``<think>...</think>`` reasoning blocks some models emit."""
    return _THINK_RE.sub("", text or "").strip()


def estimate_tokens(*texts: str) -> int:
    """Rough token estimate (about 4 characters per token for English)."""
    return sum(len(t or "") for t in texts) // 4 + 1


@dataclass(slots=True)
class LLMResult:
    text: str
    provider: str
    model: str
    tokens: int


# ------------------------------------------------------------------ #
# Clients
# ------------------------------------------------------------------ #
class BaseLLMClient(ABC):
    name: str
    #: Largest prompt (system + user, in characters) this provider accepts.
    max_input_chars: int

    @property
    @abstractmethod
    def model(self) -> str: ...

    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    async def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        json_mode: bool = False,
    ) -> LLMResult: ...

    async def _post(self, url: str, *, json: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
                resp = await client.post(url, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"{self.name}: {type(exc).__name__}: {exc}") from exc
        if resp.status_code >= 400:
            raise LLMProviderError(f"{self.name}: HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            return resp.json()
        except ValueError as exc:
            raise LLMProviderError(f"{self.name}: invalid JSON response") from exc


class OpenAICompatibleClient(BaseLLMClient):
    """Groq, DeepSeek, OpenRouter: ``POST {base}/chat/completions``."""

    def __init__(self, name: str, base_url: str, api_key: str, model: str, max_input_chars: int) -> None:
        self.name = name
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self.max_input_chars = max_input_chars

    @property
    def model(self) -> str:
        return self._model

    def is_configured(self) -> bool:
        return bool(self._api_key and self._model)

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        reasoning = "gpt-oss" in self._model  # reasoning model: keep thinking short, leave room to answer
        if reasoning:
            body["reasoning_effort"] = "low"
            body["max_tokens"] = max_tokens + 800
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            data = await self._post(f"{self._base_url}/chat/completions", json=body, headers=headers)
        except LLMProviderError as exc:
            if not (reasoning and "reasoning" in str(exc).lower()):
                raise
            body.pop("reasoning_effort", None)
            data = await self._post(f"{self._base_url}/chat/completions", json=body, headers=headers)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMProviderError(f"{self.name}: unexpected response shape") from exc
        text = strip_think(text)
        if not text:
            raise LLMProviderError(f"{self.name}: empty answer")
        usage = data.get("usage") or {}
        tokens = int(usage.get("total_tokens") or estimate_tokens(system, user, text))
        return LLMResult(text=text, provider=self.name, model=self._model, tokens=tokens)


class GeminiClient(BaseLLMClient):
    """Google Gemini ``generateContent`` REST API."""

    name = "gemini"
    max_input_chars = 600_000

    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    def is_configured(self) -> bool:
        return bool(self._api_key and self._model)

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        gen: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": temperature}
        if json_mode:
            gen["responseMimeType"] = "application/json"
        if "flash" in self._model:
            # Thinking tokens count against maxOutputTokens; summaries do not need them.
            gen["thinkingConfig"] = {"thinkingBudget": 0}
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": gen,
        }
        url = f"{self._base_url}/models/{self._model}:generateContent"
        try:
            data = await self._post(url, json=body, headers={"x-goog-api-key": self._api_key})
        except LLMProviderError as exc:
            if "thinking" not in str(exc).lower() or "thinkingConfig" not in gen:
                raise
            gen.pop("thinkingConfig")  # this model cannot switch thinking off
            data = await self._post(url, json=body, headers={"x-goog-api-key": self._api_key})
        try:
            candidate = data["candidates"][0]
            parts = candidate.get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMProviderError(f"gemini: no candidates ({str(data)[:200]})") from exc
        text = strip_think(text)
        if not text:
            raise LLMProviderError(f"gemini: empty answer (finishReason={candidate.get('finishReason')})")
        usage = data.get("usageMetadata") or {}
        tokens = int(usage.get("totalTokenCount") or estimate_tokens(system, user, text))
        return LLMResult(text=text, provider=self.name, model=self._model, tokens=tokens)


class OllamaClient(BaseLLMClient):
    """Local Ollama ``/api/chat`` (num_ctx from settings, stream=false)."""

    name = "ollama"

    def __init__(self, base_url: str, model: str, num_ctx: int, enabled: bool) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._num_ctx = num_ctx
        self._enabled = enabled
        self._think_supported = True
        # ~3 chars/token, leave room for the answer.
        self.max_input_chars = max(2_000, int(num_ctx * 3 * 0.75))

    @property
    def model(self) -> str:
        return self._model

    def is_configured(self) -> bool:
        return self._enabled and bool(self._model)

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "options": {"num_ctx": self._num_ctx, "num_predict": max_tokens, "temperature": temperature},
        }
        if json_mode:
            body["format"] = "json"
        if self._think_supported:
            body["think"] = False
        try:
            data = await self._post(f"{self._base_url}/api/chat", json=body, headers={})
        except LLMProviderError as exc:
            # Older Ollama (or a non-thinking model) rejects "think": retry once without it.
            if "think" in str(exc).lower() and self._think_supported:
                self._think_supported = False
                body.pop("think", None)
                data = await self._post(f"{self._base_url}/api/chat", json=body, headers={})
            else:
                raise
        text = strip_think((data.get("message") or {}).get("content") or "")
        if not text:
            raise LLMProviderError("ollama: empty answer")
        tokens = int((data.get("prompt_eval_count") or 0) + (data.get("eval_count") or 0)) or estimate_tokens(
            system, user, text
        )
        return LLMResult(text=text, provider=self.name, model=self._model, tokens=tokens)

    async def embed(self, text: str) -> list[float] | None:
        """768-dim embedding via ``OLLAMA_EMBED_MODEL`` (None when disabled/failed)."""
        if not (self._enabled and settings.OLLAMA_EMBED_MODEL):
            return None
        try:
            data = await self._post(
                f"{self._base_url}/api/embed",
                json={"model": settings.OLLAMA_EMBED_MODEL, "input": text},
                headers={},
            )
            vec = (data.get("embeddings") or [None])[0]
        except (LLMProviderError, IndexError, TypeError):
            logger.warning("Ollama embedding failed; using keyword search")
            return None
        if not isinstance(vec, list) or len(vec) != 768:
            return None
        return [float(x) for x in vec]


# ------------------------------------------------------------------ #
# Router (provider fallback)
# ------------------------------------------------------------------ #
def _build_clients() -> dict[str, BaseLLMClient]:
    return {
        "groq": OpenAICompatibleClient(
            "groq", settings.GROQ_BASE_URL, settings.GROQ_API_KEY, settings.GROQ_MODEL, 24_000
        ),
        "gemini": GeminiClient(settings.GEMINI_BASE_URL, settings.GEMINI_API_KEY, settings.GEMINI_MODEL),
        "deepseek": OpenAICompatibleClient(
            "deepseek", settings.DEEPSEEK_BASE_URL, settings.DEEPSEEK_API_KEY, settings.DEEPSEEK_MODEL, 160_000
        ),
        "ollama": OllamaClient(
            settings.OLLAMA_BASE_URL, settings.OLLAMA_MODEL, settings.OLLAMA_NUM_CTX, settings.OLLAMA_ENABLED
        ),
    }


def _order(raw: str) -> list[str]:
    return [p.strip().lower() for p in raw.split(",") if p.strip()]


class LLMRouter:
    """Tries the configured providers for a task in order."""

    def __init__(self, clients: dict[str, BaseLLMClient] | None = None) -> None:
        self.clients = clients if clients is not None else _build_clients()

    def providers_for(self, task: Task) -> list[BaseLLMClient]:
        raw = settings.LLM_SUMMARY_PROVIDERS if task == "summary" else settings.LLM_CHAT_PROVIDERS
        out: list[BaseLLMClient] = []
        for name in _order(raw):
            client = self.clients.get(name)
            if client is not None and client.is_configured() and client not in out:
                out.append(client)
        return out

    def is_available(self, task: Task) -> bool:
        return bool(self.providers_for(task))

    def prefers_local(self, task: Task) -> bool:
        """True when the first provider runs on this machine (slow on a CPU)."""
        providers = self.providers_for(task)
        return bool(providers) and providers[0].name == "ollama"

    def max_input_chars(self, task: Task) -> int:
        """Prompt size the first (preferred) provider accepts; 0 when none is configured."""
        providers = self.providers_for(task)
        return providers[0].max_input_chars if providers else 0

    def min_input_chars(self, task: Task) -> int:
        providers = self.providers_for(task)
        return min((p.max_input_chars for p in providers), default=0)

    async def complete(
        self,
        task: Task,
        system: str,
        user: str,
        *,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        json_mode: bool = False,
        redis: Any = None,  # noqa: ANN401
        user_id: uuid.UUID | None = None,
    ) -> LLMResult:
        """Run the task on the first provider that works.

        With ``redis`` the call is charged to the monthly token budget: the estimate is
        reserved first (:class:`LlmBudgetExceededError` when it does not fit), then
        corrected to the real token count, or given back if every provider fails.
        """
        providers = self.providers_for(task)
        if not providers:
            raise LLMUnavailableError(
                "No AI provider is configured. Set GROQ_API_KEY or GEMINI_API_KEY on the server."
            )
        estimate = max(1, (len(system) + len(user)) // 4) + max_tokens
        if redis is not None and not await usage.reserve_tokens(redis, estimate, user_id):
            raise LlmBudgetExceededError("Monthly LLM token budget exhausted; try again later.")
        try:
            result = await self._complete(
                providers, task, system, user, max_tokens, temperature, json_mode
            )
        except BaseException:
            if redis is not None:
                await usage.release_tokens(redis, estimate, user_id)
            raise
        if redis is not None and result.tokens > 0:
            await usage.release_tokens(redis, estimate - result.tokens, user_id)
        return result

    async def _complete(
        self,
        providers: list[BaseLLMClient],
        task: Task,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float,
        json_mode: bool,
    ) -> LLMResult:
        size = len(system) + len(user)
        errors: list[str] = []
        for client in providers:
            if size > client.max_input_chars:
                errors.append(f"{client.name}: prompt too large")
                continue
            try:
                return await client.complete(
                    system, user, max_tokens=max_tokens, temperature=temperature, json_mode=json_mode
                )
            except LLMProviderError as exc:
                logger.warning("LLM provider failed, trying next: %s", exc)
                errors.append(str(exc)[:200])
        logger.error("All LLM providers failed for %s: %s", task, errors)
        raise LLMUnavailableError("The AI service is unavailable right now. Please try again later.")

    async def embed(self, text: str) -> list[float] | None:
        ollama = self.clients.get("ollama")
        if isinstance(ollama, OllamaClient):
            return await ollama.embed(text)
        return None


_router: LLMRouter | None = None


def get_llm_router() -> LLMRouter:
    """Shared router (FastAPI dependency; override in tests)."""
    global _router  # noqa: PLW0603
    if _router is None:
        _router = LLMRouter()
    return _router


# ------------------------------------------------------------------ #
# Per-user daily token budget (Redis)
# ------------------------------------------------------------------ #
def _budget_key(user_id: uuid.UUID) -> str:
    return f"llm:budget:{user_id}:{datetime.now(UTC):%Y%m%d}"


async def ensure_budget(redis: Any, user_id: uuid.UUID, estimated_tokens: int) -> None:  # noqa: ANN401
    """Raise :class:`LlmBudgetExceededError` when the user's budget cannot cover the call."""
    limit = settings.LLM_DAILY_TOKEN_BUDGET
    if limit <= 0 or redis is None:
        return
    try:
        used = int(await redis.get(_budget_key(user_id)) or 0)
    except Exception:  # noqa: BLE001 - Redis down / fake client: fail open
        logger.debug("LLM budget check skipped (Redis unavailable)")
        return
    if used + estimated_tokens > limit:
        raise LlmBudgetExceededError("Daily AI usage limit reached. Please try again tomorrow.")


async def record_usage(redis: Any, user_id: uuid.UUID, tokens: int) -> None:  # noqa: ANN401
    if settings.LLM_DAILY_TOKEN_BUDGET <= 0 or redis is None or tokens <= 0:
        return
    key = _budget_key(user_id)
    try:
        await redis.incrby(key, tokens)
        await redis.expire(key, 2 * 24 * 3600)
    except Exception:  # noqa: BLE001
        logger.debug("LLM usage not recorded (Redis unavailable)")
