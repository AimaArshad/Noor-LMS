"""Voice Q&A index: passages per page, code kept whole, hybrid search with page numbers."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.document_chunk import DocumentChunk
from app.models.document_page import DocumentPage
from app.services.chunking import chunk_page
from app.services.indexing import keyword_query
from tests.test_ocr_pipeline import (
    API,
    FakeOcr,
    _create_ocr_audiobook,
    _run_build,
    _zip,
)


# --------------------------------------------------------------------------- #
# Chunking (pure)
# --------------------------------------------------------------------------- #
def test_code_is_one_passage_with_the_sentence_before_it() -> None:
    md = (
        "# Loops\n\nA loop repeats code.\n\nThis program prints 0 to 2:\n"
        "```python\nfor i in range(3):\n\n    print(i)\n```\n\n## While\n\nChecks first."
    )
    chunks, topic = chunk_page(md, "A flow chart of a loop.")
    kinds = [c.kind for c in chunks]
    assert kinds == ["text", "code", "text", "picture"]
    code = chunks[1]
    assert code.language == "python" and "print(i)" in code.text
    assert code.text.startswith("This program prints 0 to 2:")
    assert code.section_title == "Loops"
    assert chunks[2].section_title == "While" and topic == "While"
    assert chunks[0].text.startswith("Loops")  # topic name searchable


def test_long_text_is_split_and_topic_carries_over() -> None:
    para = " ".join(f"Sentence number {i} explains something." for i in range(80))
    chunks, topic = chunk_page(para, "", "Arrays")
    assert len(chunks) >= 3
    assert all(len(c.text) <= 1200 for c in chunks)
    assert all(c.section_title == "Arrays" for c in chunks) and topic == "Arrays"


def test_keyword_query_drops_question_words() -> None:
    assert keyword_query("What does range() do in loops?") == "range | loops"
    assert keyword_query("what is the") == ""


def test_e5_pooling_and_normalisation() -> None:
    import numpy as np

    from app.ai.embeddings import E5OnnxEmbedder

    class Enc:
        def __init__(self, n: int) -> None:
            self.ids = [5] * n + [1] * (3 - n)
            self.attention_mask = [1] * n + [0] * (3 - n)

    class Tok:
        def encode_batch(self, texts):
            return [Enc(2 if t.startswith("query") else 3) for t in texts]

    class Sess:
        def run(self, _, feeds):
            b, t = feeds["input_ids"].shape
            hidden = np.ones((b, t, 384), dtype=np.float32)
            hidden[:, 2, :] = 100.0  # padding position must be ignored for queries
            return [hidden]

    import threading

    emb = object.__new__(E5OnnxEmbedder)
    emb.tokenizer, emb.session, emb.input_names, emb._lock = Tok(), Sess(), {"input_ids", "attention_mask"}, threading.Lock()
    q = emb.embed_query("hi")
    assert abs(sum(x * x for x in q) - 1.0) < 1e-6
    assert abs(q[0] - q[1]) < 1e-9  # padding ignored -> all ones -> uniform
    assert len(emb.embed_passages(["a", "b"])) == 2


# --------------------------------------------------------------------------- #
# Build + search through the API
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_handwritten_pages_are_indexed_and_searchable(client: AsyncClient, session_maker) -> None:
    ctx, ab_id = await _create_ocr_audiobook(client, _zip(["p1.jpg", "p2.jpg", "p3.jpg"]), "notes.zip", "application/zip")
    await _run_build(ab_id, FakeOcr())

    async with session_maker() as db:
        chunks = (await db.execute(
            select(DocumentChunk).where(DocumentChunk.audiobook_id == uuid.UUID(ab_id))
            .order_by(DocumentChunk.page_index, DocumentChunk.position)
        )).scalars().all()
    assert {c.page_label for c in chunks} == {"11", "12", "13"}
    code = [c for c in chunks if c.kind == "code"]
    assert len(code) == 1 and code[0].language == "python" and code[0].page_label == "12"
    assert all(c.embedding is not None and len(c.embedding) == 384 for c in chunks)
    assert code[0].section_title == "Loops"  # topic carried from page 1

    r = await client.get(f"{API}/audiobooks/{ab_id}/passages", params={"q": "for i in range print"}, headers=ctx["student"])
    assert r.status_code == 200, r.text
    hits = r.json()
    assert hits[0]["kind"] == "code" and hits[0]["page_label"] == "12"

    r = await client.get(f"{API}/audiobooks/{ab_id}/passages", params={"q": "while loop checks"}, headers=ctx["student"])
    assert r.json()[0]["page_label"] == "13"


@pytest.mark.asyncio
async def test_search_still_works_when_embeddings_fail(client: AsyncClient, session_maker, monkeypatch) -> None:
    def broken():
        raise RuntimeError("model download blocked")

    monkeypatch.setattr("app.ai.embeddings.get_embedder", broken)
    ctx, ab_id = await _create_ocr_audiobook(client, _zip(["p1.jpg", "p2.jpg", "p3.jpg"]), "notes.zip", "application/zip")
    await _run_build(ab_id, FakeOcr())
    m = (await client.get(f"{API}/audiobooks/{ab_id}/manifest", headers=ctx["teacher"])).json()
    assert m["status"] == "ready"  # audiobook unaffected

    async with session_maker() as db:
        chunks = (await db.execute(
            select(DocumentChunk).where(DocumentChunk.audiobook_id == uuid.UUID(ab_id))
        )).scalars().all()
    assert chunks and all(c.embedding is None for c in chunks)
    r = await client.get(f"{API}/audiobooks/{ab_id}/passages", params={"q": "while"}, headers=ctx["student"])
    assert r.status_code == 200 and r.json()[0]["page_label"] == "13"


@pytest.mark.asyncio
async def test_typed_document_is_indexed_before_speech(client: AsyncClient, session_maker) -> None:
    from tests.test_ocr_pipeline import FakeTTS, patch  # reuse fakes

    text = (
        "Chapter 1: Variables\n\n" + "A variable stores a value so the program can use it later. " * 4
        + "\n\nChapter 2: Functions\n\n" + "A function groups steps under one name so they can be reused. " * 4 + "\n"
    )
    ctx, ab_id = await _create_ocr_audiobook(client, text.encode(), "notes.txt", "text/plain")
    import asyncio

    from app.worker.audiobook_tasks import _build_audiobook_sync

    with patch("app.services.tts_service.TTSService", FakeTTS), patch("app.services.tts_service.build_providers", return_value=[]):
        await asyncio.to_thread(_build_audiobook_sync, ab_id)

    async with session_maker() as db:
        pages = (await db.execute(
            select(DocumentPage).where(DocumentPage.audiobook_id == uuid.UUID(ab_id))
        )).scalars().all()
        chunks = (await db.execute(
            select(DocumentChunk).where(DocumentChunk.audiobook_id == uuid.UUID(ab_id))
        )).scalars().all()
    assert pages and all(p.source == "text" for p in pages)
    assert chunks
    r = await client.get(f"{API}/audiobooks/{ab_id}/passages", params={"q": "function groups"}, headers=ctx["student"])
    assert "function" in r.json()[0]["text"].lower()


@pytest.mark.asyncio
async def test_passages_need_class_membership(client: AsyncClient) -> None:
    from tests.test_ocr_pipeline import _png

    _ctx, ab_id = await _create_ocr_audiobook(client, _png(), "page.png", "image/png")
    r = await client.get(f"{API}/audiobooks/{ab_id}/passages", params={"q": "x"})
    assert r.status_code == 401
