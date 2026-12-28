"""POST /accessibility/summarize with a fake LLM (no network)."""

from __future__ import annotations

import uuid

import pytest_asyncio
from httpx import AsyncClient

from app.main import app
from app.models import Audiobook, AudiobookSection, AudiobookSegment
from app.services.llm_service import LLMResult, LLMRouter, get_llm_router
from tests.helpers import API, classroom_context
from tests.test_study_units import FakeClient

URL = f"{API}/accessibility/summarize"
DOC = (b"Photosynthesis is the process by which green plants make food from sunlight, "
       b"water and carbon dioxide. Chlorophyll absorbs the light. Oxygen is released.")


class Fake(FakeClient):
    def __init__(self) -> None:
        super().__init__("groq")
        self.prompts: list[str] = []

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        self.calls += 1
        self.prompts.append(user)
        return LLMResult(text="**Plants** make food. Oxygen is released.", provider="groq", model="f", tokens=10)


@pytest_asyncio.fixture
async def fake(client: AsyncClient):  # noqa: ANN001, ANN201
    f = Fake()
    app.dependency_overrides[get_llm_router] = lambda: LLMRouter({"groq": f})
    return f


async def _doc(client: AsyncClient) -> tuple[dict, str]:
    ctx = await classroom_context(client)
    resp = await client.post(
        f"{API}/files/upload", files={"file": ("bio.txt", DOC, "text/plain")}, headers=ctx["teacher"]
    )
    assert resp.status_code == 201, resp.text
    fid = resp.json()["id"]
    r = await client.post(
        f"{API}/classrooms/{ctx['cid']}/materials",
        json={"title": "Bio", "attachments": [{"file_id": fid, "name": "bio.txt"}]},
        headers=ctx["teacher"],
    )
    assert r.status_code == 201, r.text
    return ctx, fid


async def test_text_path_and_speakable_output(client: AsyncClient, fake) -> None:  # noqa: ANN001
    ctx = await classroom_context(client)
    resp = await client.post(URL, json={"text": "Plants make food using light."}, headers=ctx["student"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["language"] == "en" and body["truncated"] is False
    assert "*" not in body["summary_text"]


async def test_file_path(client: AsyncClient, fake) -> None:  # noqa: ANN001
    ctx, fid = await _doc(client)
    resp = await client.post(URL, json={"file_id": fid, "style": "simple"}, headers=ctx["student"])
    assert resp.status_code == 200, resp.text
    assert "Photosynthesis" in fake.prompts[0]


async def test_chapter_path_and_not_found(client: AsyncClient, fake, session_maker) -> None:  # noqa: ANN001
    ctx, fid = await _doc(client)
    async with session_maker() as db:
        ab = Audiobook(classroom_id=ctx["cid"], file_id=uuid.UUID(fid), title="Bio")
        db.add(ab)
        await db.flush()
        sec = AudiobookSection(
            audiobook_id=ab.id, seq=0, level=1, number=2, title="Chapter 2", title_norm="chapter 2",
            start_page=1, first_segment_seq=0, last_segment_seq=0,
        )
        db.add(sec)
        await db.flush()
        db.add(AudiobookSegment(
            audiobook_id=ab.id, seq=0, section_id=sec.id, page_index=0, page_label="1",
            text="Respiration releases energy.", char_count=28,
        ))
        await db.commit()
    ok = await client.post(URL, json={"file_id": fid, "chapter": 2}, headers=ctx["student"])
    assert ok.status_code == 200, ok.text
    assert "Respiration" in fake.prompts[-1]
    missing = await client.post(URL, json={"file_id": fid, "chapter": 9}, headers=ctx["student"])
    assert missing.status_code == 404


async def test_bad_bodies_are_422(client: AsyncClient, fake) -> None:  # noqa: ANN001
    ctx, fid = await _doc(client)
    h = ctx["student"]
    for body in ({}, {"file_id": fid, "text": "x"}, {"text": "x", "chapter": 1}):
        assert (await client.post(URL, json=body, headers=h)).status_code == 422, body


async def test_extraction_unavailable_is_422(client: AsyncClient, fake) -> None:  # noqa: ANN001
    ctx = await classroom_context(client)
    up = await client.post(
        f"{API}/files/upload", files={"file": ("e.txt", b"   ", "text/plain")}, headers=ctx["teacher"]
    )
    if up.status_code != 201:  # empty uploads may be rejected earlier: nothing more to check
        return
    resp = await client.post(URL, json={"file_id": up.json()["id"]}, headers=ctx["teacher"])
    assert resp.status_code == 422


async def test_non_member_is_403(client: AsyncClient, fake) -> None:  # noqa: ANN001
    ctx, fid = await _doc(client)
    assert (await client.post(URL, json={"file_id": fid}, headers=ctx["outsider"])).status_code == 403


async def test_long_text_is_truncated(client: AsyncClient, fake) -> None:  # noqa: ANN001
    ctx = await classroom_context(client)
    resp = await client.post(URL, json={"text": "word " * 4000}, headers=ctx["student"])
    assert resp.status_code == 200 and resp.json()["truncated"] is True


async def test_cache_hit_skips_llm_and_redis_down_still_works(  # noqa: ANN001
    client: AsyncClient, fake, fake_redis, monkeypatch
) -> None:
    ctx = await classroom_context(client)
    body = {"text": "Plants make food using light."}
    await client.post(URL, json=body, headers=ctx["student"])
    await client.post(URL, json=body, headers=ctx["student"])
    assert fake.calls == 1

    async def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise ConnectionError("redis down")

    monkeypatch.setattr(fake_redis, "get", boom)
    monkeypatch.setattr(fake_redis, "set", boom)
    resp = await client.post(URL, json={"text": "A different text about cells."}, headers=ctx["student"])
    assert resp.status_code == 200


async def test_no_provider_is_503(client: AsyncClient) -> None:
    app.dependency_overrides[get_llm_router] = lambda: LLMRouter({})
    ctx = await classroom_context(client)
    resp = await client.post(URL, json={"text": "Plants make food."}, headers=ctx["student"])
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "llm_unavailable"
