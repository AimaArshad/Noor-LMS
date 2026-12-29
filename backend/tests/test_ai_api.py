"""API tests for /ai/health and /ai/warm-up (Ollama is mocked)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.ai.ollama_client import OllamaError
from tests.helpers import API, make_user

pytestmark = pytest.mark.asyncio

AI = f"{API}/ai"


async def test_health_requires_login(client: AsyncClient) -> None:
    assert (await client.get(f"{AI}/health")).status_code == 401


async def test_health_reports_models(client: AsyncClient) -> None:
    headers = await make_user(client, "ai-health@example.com")
    with (
        patch("app.ai.ollama_client.AsyncOllamaClient.list_models", AsyncMock(return_value=["qwen3-vl:4b-instruct"])),
        patch("app.ai.ollama_client.AsyncOllamaClient.loaded_models", AsyncMock(return_value=["qwen3-vl:4b-instruct"])),
    ):
        resp = await client.get(f"{AI}/health", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ollama_reachable"] is True
    assert body["ocr_model_pulled"] is True and body["qa_model_pulled"] is True
    assert body["loaded_models"] == ["qwen3-vl:4b-instruct"]
    assert isinstance(body["pgvector_enabled"], bool)


async def test_health_when_ollama_down(client: AsyncClient) -> None:
    headers = await make_user(client, "ai-down@example.com")
    with patch(
        "app.ai.ollama_client.AsyncOllamaClient.list_models",
        AsyncMock(side_effect=OllamaError("Ollama is not reachable")),
    ):
        resp = await client.get(f"{AI}/health", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ollama_reachable"] is False
    assert body["ocr_model_pulled"] is False
    assert "not reachable" in body["detail"]


async def test_warm_up_is_teacher_only(client: AsyncClient) -> None:
    student = await make_user(client, "ai-student@example.com", role="student")
    assert (await client.post(f"{AI}/warm-up", headers=student)).status_code == 403

    teacher = await make_user(client, "ai-teacher@example.com", role="teacher")
    with patch("app.ai.ollama_client.AsyncOllamaClient.warm_up", AsyncMock(return_value=None)) as warm:
        resp = await client.post(f"{AI}/warm-up", headers=teacher)
    assert resp.status_code == 204
    warm.assert_awaited()
