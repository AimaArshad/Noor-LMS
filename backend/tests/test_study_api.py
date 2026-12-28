"""API tests for the study assistant (needs Postgres, like the other API tests).

The LLM is replaced by a fake provider, so no network or API key is needed.
"""

from __future__ import annotations

import uuid

import pytest_asyncio
from httpx import AsyncClient

from app.api.v1.routers.study import get_session_factory
from app.main import app
from app.services.llm_service import LLMResult, LLMRouter, get_llm_router
from app.services.study_service import OUTSIDE_MARKER
from tests.helpers import API, classroom_context
from tests.test_study_units import FakeClient

STUDY = f"{API}/study"

PHOTOSYNTHESIS = (
    "Chapter 1 Photosynthesis\n\n"
    "Photosynthesis is the process by which green plants make food. Chlorophyll in the "
    "leaves absorbs sunlight. The plant uses light energy to turn carbon dioxide and water "
    "into glucose and oxygen. Oxygen is released into the air through the stomata.\n\n"
    "Chapter 2 Respiration\n\n"
    "Respiration releases the energy stored in glucose. It happens in the mitochondria of "
    "every living cell and produces carbon dioxide and water as waste products.\n"
).encode()


class RecordingClient(FakeClient):
    """Fake provider that remembers prompts and answers by question type."""

    def __init__(self) -> None:
        super().__init__("groq")
        self.prompts: list[str] = []

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        self.calls += 1
        self.prompts.append(user)
        if "<material>" in user and "Question:" in user:
            text = "Chlorophyll absorbs sunlight, as the notes in photosynthesis.txt explain."
        elif "Question:" in user:
            text = "Argentina won the 2022 final."  # no marker on purpose: the service adds it
        else:
            text = "## Summary\n**Photosynthesis** makes glucose. Respiration releases energy."
        return LLMResult(text=text, provider="groq", model="fake", tokens=20)


@pytest_asyncio.fixture
async def llm(client: AsyncClient, session_maker):  # noqa: ANN001, ANN201
    fake = RecordingClient()
    router = LLMRouter({"groq": fake})
    app.dependency_overrides[get_llm_router] = lambda: router
    app.dependency_overrides[get_session_factory] = lambda: session_maker
    return fake


async def _upload(client: AsyncClient, headers: dict, name: str, data: bytes) -> str:
    resp = await client.post(
        f"{API}/files/upload", files={"file": (name, data, "text/plain")}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _shared_doc(client: AsyncClient) -> tuple[dict, str]:
    ctx = await classroom_context(client)
    fid = await _upload(client, ctx["teacher"], "photosynthesis.txt", PHOTOSYNTHESIS)
    resp = await client.post(
        f"{API}/classrooms/{ctx['cid']}/materials",
        json={"title": "Biology notes", "attachments": [{"file_id": fid, "name": "photosynthesis.txt"}]},
        headers=ctx["teacher"],
    )
    assert resp.status_code == 201, resp.text
    return ctx, fid


async def test_sources_list_class_documents(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx, fid = await _shared_doc(client)
    resp = await client.get(f"{STUDY}/classrooms/{ctx['cid']}/sources", headers=ctx["student"])
    assert resp.status_code == 200, resp.text
    assert [s["file_id"] for s in resp.json()] == [fid]
    outsider = await client.get(f"{STUDY}/classrooms/{ctx['cid']}/sources", headers=ctx["outsider"])
    assert outsider.status_code == 404


async def test_summary_generated_then_cached(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx, fid = await _shared_doc(client)
    url = f"{STUDY}/files/{fid}/summary"

    first = await client.post(url, json={"mode": "brief"}, headers=ctx["student"])
    assert first.status_code in (200, 202), first.text

    got = await client.get(url, params={"mode": "brief"}, headers=ctx["student"])
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["status"] == "ready", body
    assert "Photosynthesis makes glucose" in body["content"]
    assert "#" not in body["content"] and "**" not in body["content"]  # speakable
    calls = llm.calls

    again = await client.post(url, json={"mode": "brief"}, headers=ctx["student"])
    assert again.status_code == 200 and again.json()["status"] == "ready"
    assert llm.calls == calls  # served from cache

    # The document text is wrapped in delimiters (prompt-injection guard).
    assert "<material>" in llm.prompts[0]


async def test_summary_access_rules(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx, fid = await _shared_doc(client)
    forbidden = await client.post(f"{STUDY}/files/{fid}/summary", json={}, headers=ctx["outsider"])
    assert forbidden.status_code == 403
    missing = await client.post(f"{STUDY}/files/{uuid.uuid4()}/summary", json={}, headers=ctx["student"])
    assert missing.status_code == 404
    bad_mode = await client.post(f"{STUDY}/files/{fid}/summary", json={"mode": "poem"}, headers=ctx["student"])
    assert bad_mode.status_code == 422


async def test_extraction_unavailable_is_422(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx = await classroom_context(client)
    fid = await _upload(client, ctx["teacher"], "tiny.txt", b"hi there")
    resp = await client.post(f"{STUDY}/files/{fid}/summary", json={}, headers=ctx["teacher"])
    assert resp.status_code == 422
    assert resp.json()["error"]["message"] == "extraction unavailable"
    ask = await client.post(
        f"{STUDY}/ask", json={"question": "What is this about?", "file_ids": [fid]}, headers=ctx["teacher"]
    )
    assert ask.status_code == 422
    assert llm.calls == 0  # never asked the model with empty context


async def test_no_provider_is_503(client: AsyncClient, session_maker) -> None:  # noqa: ANN001
    app.dependency_overrides[get_llm_router] = lambda: LLMRouter({})
    ctx, fid = await _shared_doc(client)
    resp = await client.post(f"{STUDY}/files/{fid}/summary", json={}, headers=ctx["student"])
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "llm_unavailable"


async def test_ask_grounded_in_documents(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx, fid = await _shared_doc(client)
    resp = await client.post(
        f"{STUDY}/ask",
        json={"question": "What does chlorophyll absorb during photosynthesis?", "file_ids": [fid]},
        headers=ctx["student"],
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["grounded"] is True
    assert body["sources"] and body["sources"][0]["file_id"] == fid
    assert "Chlorophyll absorbs sunlight" in body["answer"]


async def test_ask_outside_material_is_labelled(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx, _fid = await _shared_doc(client)
    resp = await client.post(
        f"{STUDY}/ask",
        json={"question": "Who won the 2022 football world cup final?", "classroom_id": str(ctx["cid"])},
        headers=ctx["student"],
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["grounded"] is False and body["sources"] == []
    assert body["answer"].startswith(OUTSIDE_MARKER)

    no_scope = await client.post(f"{STUDY}/ask", json={"question": "What is gravity?"}, headers=ctx["student"])
    assert no_scope.status_code == 200
    assert no_scope.json()["answer"].startswith(OUTSIDE_MARKER)


async def test_voice_question_is_handed_to_the_client(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx, fid = await _shared_doc(client)
    resp = await client.post(
        f"{API}/voice/command",
        json={"text": "what does chlorophyll absorb in photosynthesis", "file_id": fid},
        headers=ctx["student"],
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # /voice/command only parses: the client then calls /accessibility/ask-and-speak
    assert body["intent"] == "ask" and body["action"] == "ask_question"
    assert body["params"]["question"].startswith("what does chlorophyll")
    assert body["params"]["file_id"] == fid
    assert llm.calls == 0

    summ = await client.post(
        f"{API}/voice/command", json={"text": "summarize this document", "file_id": fid}, headers=ctx["student"]
    )
    assert summ.json()["action"] == "summarize_file"
    assert summ.json()["target"]["file_id"] == fid


async def test_voice_summarize_without_context(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx = await classroom_context(client)
    resp = await client.post(f"{API}/voice/command", json={"text": "summarize the book"}, headers=ctx["student"])
    assert resp.status_code == 200
    assert resp.json()["action"] == "none"


async def test_voice_accepts_language_field(client: AsyncClient, llm) -> None:  # noqa: ANN001
    ctx = await classroom_context(client)
    resp = await client.post(f"{API}/voice/command", json={"text": "help", "language": "en"}, headers=ctx["student"])
    assert resp.status_code == 200
