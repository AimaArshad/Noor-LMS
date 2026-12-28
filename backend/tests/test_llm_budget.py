"""Monthly LLM token budget and the rate limits of the LLM endpoints."""

from __future__ import annotations

import logging

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.rate_limit import limiter
from app.main import app
from app.services import llm_usage_service as usage
from app.services.llm_service import LlmBudgetExceededError, LLMRouter, LLMUnavailableError, get_llm_router
from tests.conftest import FakeRedis
from tests.helpers import API, classroom_context
from tests.test_study_units import FakeClient

SUMMARIZE = f"{API}/accessibility/summarize"


@pytest.fixture
def small_limit(monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setattr(settings, "LLM_MONTHLY_TOKEN_LIMIT", 5_000)
    monkeypatch.setattr(settings, "LLM_USER_MONTHLY_TOKEN_LIMIT", None)


async def test_reservation_is_adjusted_to_real_tokens(small_limit) -> None:  # noqa: ANN001
    redis = FakeRedis()
    client = FakeClient("groq")  # reports 10 tokens
    await LLMRouter({"groq": client}).complete("chat", "s", "u", max_tokens=500, redis=redis)
    assert await usage.get_monthly_tokens(redis) == 10


async def test_exception_releases_reservation(small_limit) -> None:  # noqa: ANN001
    redis = FakeRedis()
    with pytest.raises(LLMUnavailableError):
        await LLMRouter({"groq": FakeClient("groq", fail=True)}).complete(
            "chat", "s", "u", max_tokens=500, redis=redis
        )
    assert await usage.get_monthly_tokens(redis) == 0


async def test_limit_boundary(small_limit) -> None:  # noqa: ANN001
    redis = FakeRedis()
    assert await usage.reserve_tokens(redis, 5_000) is True  # exactly at the limit
    assert await usage.reserve_tokens(redis, 1) is False  # one over
    assert await usage.get_monthly_tokens(redis) == 5_000  # rejected reservation was undone
    assert await usage.remaining_tokens(redis) == 0
    with pytest.raises(LlmBudgetExceededError):
        await LLMRouter({"groq": FakeClient("groq")}).complete("chat", "s", "u", redis=redis)


async def test_per_user_limit(small_limit, monkeypatch) -> None:  # noqa: ANN001
    import uuid

    monkeypatch.setattr(settings, "LLM_USER_MONTHLY_TOKEN_LIMIT", 100)
    redis, uid = FakeRedis(), uuid.uuid4()
    assert await usage.reserve_tokens(redis, 100, uid) is True
    assert await usage.reserve_tokens(redis, 1, uid) is False
    assert await usage.get_monthly_tokens(redis) == 100  # global undone for the rejected call


async def test_redis_down_allows_call_and_warns(small_limit, caplog, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(usage, "_last_warning", 0.0)

    class Broken:
        async def incrby(self, *a, **k):  # noqa: ANN002, ANN003, ANN202
            raise ConnectionError("down")

        decrby = get = incrby

    client = FakeClient("groq")
    with caplog.at_level(logging.WARNING, logger="educonnect.llm.usage"):
        result = await LLMRouter({"groq": client}).complete("chat", "s", "u", redis=Broken())
    assert result.provider == "groq" and client.calls == 1
    assert any("Redis unavailable" in r.message for r in caplog.records)


async def test_exhausted_budget_returns_exact_429_and_skips_provider(  # noqa: ANN001
    client: AsyncClient, fake_redis, small_limit
) -> None:
    fake = FakeClient("groq")
    app.dependency_overrides[get_llm_router] = lambda: LLMRouter({"groq": fake})
    fake_redis.store[usage.global_key()] = "5000"
    ctx = await classroom_context(client)
    resp = await client.post(SUMMARIZE, json={"text": "Plants make food."}, headers=ctx["student"])
    assert resp.status_code == 429
    assert resp.json() == {
        "error": {
            "code": "llm_budget_exhausted",
            "message": "Monthly LLM token budget exhausted; try again later.",
            "suggested_action": "retry_after_reset",
        }
    }
    assert fake.calls == 0


async def test_summarize_rate_limit_is_distinct_from_budget(client: AsyncClient) -> None:
    app.dependency_overrides[get_llm_router] = lambda: LLMRouter({"groq": FakeClient("groq")})
    ctx = await classroom_context(client)
    limiter.enabled = True
    try:
        codes = []
        for _ in range(6):
            r = await client.post(SUMMARIZE, json={"text": "Plants make food."}, headers=ctx["student"])
            codes.append(r.status_code)
        assert codes[:5] == [200] * 5
        assert codes[5] == 429
        assert r.json()["error"]["code"] != "llm_budget_exhausted"
    finally:
        limiter.enabled = False
