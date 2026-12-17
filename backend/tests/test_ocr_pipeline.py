"""Handwritten notes -> OCR -> audiobook, with the vision model and TTS faked.

Covers page images (photo, ZIP, scanned PDF), Markdown -> speech conversion,
and the page-by-page build through the real database.
"""

from __future__ import annotations

import asyncio
import io
import uuid
import zipfile
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select

from app.ai.ocr import OcrPage
from app.ai.ollama_client import OllamaError
from app.ai.page_images import (
    PageImageError,
    count_pages,
    is_image_upload,
    iter_page_images,
    zip_image_names,
)
from app.models.document_page import DocumentPage
from app.services.ocr_pages import code_to_speech, ocr_page_to_book_parts
from tests.helpers import API, classroom_context


def _png(w: int = 2000, h: int = 1500, color: str = "white") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _zip(names: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n in names:
            zf.writestr(n, _png(400, 300))
    return buf.getvalue()


def _scanned_pdf(pages: int) -> bytes:
    imgs = [Image.new("RGB", (800, 1100), "white") for _ in range(pages)]
    buf = io.BytesIO()
    imgs[0].save(buf, format="PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# Page images
# --------------------------------------------------------------------------- #
def test_photo_is_shrunk_to_max_side() -> None:
    [page] = list(iter_page_images(_png(), "image/png"))
    assert max(Image.open(io.BytesIO(page)).size) == 1280


def test_zip_pages_in_natural_order_without_junk() -> None:
    data = _zip(["notes/page10.jpg", "notes/page2.png", "__MACOSX/._page1.jpg", "readme.txt", "page1.webp"])
    assert zip_image_names(data) == ["page1.webp", "notes/page2.png", "notes/page10.jpg"]
    assert count_pages(data, "application/zip") == 3
    assert len(list(iter_page_images(data, "application/zip"))) == 3


def test_zip_without_images_is_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.txt", "x")
    with pytest.raises(PageImageError):
        list(iter_page_images(buf.getvalue(), "application/zip"))


def test_scanned_pdf_renders_each_page() -> None:
    pdf = _scanned_pdf(3)
    assert count_pages(pdf, "application/pdf") == 3
    pages = list(iter_page_images(pdf, "application/pdf"))
    assert len(pages) == 3
    assert max(Image.open(io.BytesIO(pages[0])).size) == 1280


def test_image_uploads_skip_text_extraction() -> None:
    assert is_image_upload("image/jpeg") and is_image_upload("application/zip")
    assert not is_image_upload("application/pdf")


# --------------------------------------------------------------------------- #
# Markdown -> what the listener hears
# --------------------------------------------------------------------------- #
def test_code_is_spoken_line_by_line_with_indentation() -> None:
    spoken = code_to_speech("def add(a, b):\n    return a + b\n", "python")
    assert spoken.splitlines() == [
        "Code example in python.",
        "def add open bracket a comma b close bracket colon.",
        "Indent 1, return a plus b.",
        "End of code.",
    ]


def test_page_parts_headings_text_picture_and_warning() -> None:
    ocr = OcrPage(
        page_index=1,
        markdown="# Chapter 3: Arrays\n## Searching\n- **Linear** search checks each item\nThe [unclear] is 5",
        page_description="A diagram of an array with five boxes",
        printed_page_number=42,
        legibility="partly_unclear",
    )
    page, sections = ocr_page_to_book_parts(ocr, page_index=0)
    assert page.label == "42"
    assert [(s.level, s.number, s.title) for s in sections] == [(1, 3, "Arrays"), (2, None, "Searching")]
    assert page.text.splitlines() == [
        "Note: parts of this page were hard to read.",
        "Linear search checks each item.",
        "The unclear word is 5.",
        "Picture on this page: A diagram of an array with five boxes.",
    ]


# --------------------------------------------------------------------------- #
# Full build through the database (fake model + fake TTS)
# --------------------------------------------------------------------------- #
class FakeOcr:
    def __init__(self, fail_on: int | None = None) -> None:
        self.calls: list[int] = []
        self.fail_on = fail_on

    def read_page(self, image: bytes, page_index: int) -> OcrPage:
        self.calls.append(page_index)
        if page_index == self.fail_on:
            raise OllamaError("connection refused")
        texts = {
            1: "# Loops\nA loop repeats code. It stops when the condition is false.",
            2: "More about loops on this page.\n```python\nfor i in range(3):\n    print(i)\n```",
            3: "## While loops\nA while loop checks first.",
        }
        return OcrPage(page_index=page_index, markdown=texts[page_index], printed_page_number=page_index + 10)


class FakeTTS:
    def __init__(self, *a, **k) -> None:
        pass

    async def synthesize(self, text: str, *, voice: str | None = None) -> bytes:
        return b"ID3fake-mp3"


async def _create_ocr_audiobook(client: AsyncClient, data: bytes, filename: str, mime: str) -> tuple[dict, str]:
    ctx = await classroom_context(client)
    up = await client.post(
        f"{API}/files/upload",
        headers=ctx["teacher"],
        files={"file": (filename, io.BytesIO(data), mime)},
        data={"classroom_id": str(ctx["cid"])},
    )
    assert up.status_code == 201, up.text
    r = await client.post(
        f"{API}/classrooms/{ctx['cid']}/audiobooks",
        headers=ctx["teacher"],
        json={"file_id": up.json()["id"], "title": "My handwritten notes"},
    )
    assert r.status_code in (201, 202), r.text
    return ctx, r.json()["id"]


async def _run_build(ab_id: str, ocr: FakeOcr) -> None:
    from app.worker.audiobook_tasks import _build_audiobook_sync

    with (
        patch("app.ai.ocr.get_ocr_provider", return_value=ocr),
        patch("app.services.tts_service.TTSService", FakeTTS),
        patch("app.services.tts_service.build_providers", return_value=[]),
    ):
        await asyncio.to_thread(_build_audiobook_sync, ab_id)


@pytest.mark.asyncio
async def test_zip_of_photos_becomes_a_playable_audiobook(client: AsyncClient, session_maker) -> None:
    ctx, ab_id = await _create_ocr_audiobook(
        client, _zip(["p1.jpg", "p2.jpg", "p3.jpg"]), "notes.zip", "application/zip"
    )
    ocr = FakeOcr()
    await _run_build(ab_id, ocr)
    assert ocr.calls == [1, 2, 3]  # pages read in order

    m = (await client.get(f"{API}/audiobooks/{ab_id}/manifest", headers=ctx["student"])).json()
    assert m["status"] == "ready", m.get("error")
    assert m["page_count"] == 3
    titles = [(s["title"], s["level"]) for s in m["sections"]]
    assert ("Loops", 1) in titles
    segs = sorted(m["segments"], key=lambda s: s["seq"])
    assert [s["seq"] for s in segs] == list(range(len(segs)))  # continuous numbering across pages
    assert all(s["status"] == "ready" for s in segs)
    assert {s["page_label"] for s in segs} == {"11", "12", "13"}  # printed page numbers

    async with session_maker() as db:
        pages = (await db.execute(
            select(DocumentPage).where(DocumentPage.audiobook_id == uuid.UUID(ab_id)).order_by(DocumentPage.page_index)
        )).scalars().all()
    assert [p.page_index for p in pages] == [0, 1, 2]
    assert "```python" in pages[1].markdown


@pytest.mark.asyncio
async def test_model_down_fails_with_clear_message(client: AsyncClient) -> None:
    ctx, ab_id = await _create_ocr_audiobook(client, _png(), "page.png", "image/png")
    await _run_build(ab_id, FakeOcr(fail_on=1))
    m = (await client.get(f"{API}/audiobooks/{ab_id}/manifest", headers=ctx["teacher"])).json()
    assert m["status"] == "failed"
    assert "ollama" in m["error"].lower()


@pytest.mark.asyncio
async def test_scanned_pdf_goes_through_ocr(client: AsyncClient) -> None:
    ctx, ab_id = await _create_ocr_audiobook(client, _scanned_pdf(2), "scan.pdf", "application/pdf")
    ocr = FakeOcr()
    await _run_build(ab_id, ocr)
    assert ocr.calls == [1, 2]
    m = (await client.get(f"{API}/audiobooks/{ab_id}/manifest", headers=ctx["teacher"])).json()
    assert m["status"] == "ready", m.get("error")


@pytest.mark.asyncio
async def test_camscanner_style_pdf_goes_through_ocr(client: AsyncClient) -> None:
    """A one-page scan whose only text is the scanner app's watermark."""
    from tests.test_structure_extraction import _MiniPDF

    pdf = _MiniPDF().build(["Scanned with CamScanner"])
    ctx, ab_id = await _create_ocr_audiobook(client, pdf, "camscanner.pdf", "application/pdf")
    ocr = FakeOcr()
    await _run_build(ab_id, ocr)
    assert ocr.calls == [1]
    m = (await client.get(f"{API}/audiobooks/{ab_id}/manifest", headers=ctx["teacher"])).json()
    assert m["status"] == "ready", m.get("error")


class StreamingFakeOcr:
    """Gives two paragraphs, then the page with a printed number and a picture."""

    def __init__(self) -> None:
        self.calls: list[int] = []

    def read_page(self, image: bytes, page_index: int) -> OcrPage:  # pragma: no cover - not used
        raise AssertionError("stream_page should be preferred")

    def stream_page(self, image: bytes, page_index: int):
        self.calls.append(page_index)
        yield "# Loops\n\nA loop repeats code."
        yield "It stops when the condition is false."
        yield OcrPage(
            page_index=page_index,
            markdown="# Loops\n\nA loop repeats code.\n\nIt stops when the condition is false.",
            printed_page_number=7, page_description="A flow chart.", legibility="partly_unclear",
        )


@pytest.mark.asyncio
async def test_streamed_page_is_spoken_in_pieces_and_relabelled(client: AsyncClient, session_maker) -> None:
    ctx, ab_id = await _create_ocr_audiobook(client, _png(), "page.png", "image/png")
    ocr = StreamingFakeOcr()
    await _run_build(ab_id, ocr)
    assert ocr.calls == [1]
    m = (await client.get(f"{API}/audiobooks/{ab_id}/manifest", headers=ctx["teacher"])).json()
    assert m["status"] == "ready", m.get("error")
    segs = sorted(m["segments"], key=lambda s: s["seq"])
    assert len(segs) >= 3  # paragraph 1, paragraph 2, end-of-page note
    assert {s["page_label"] for s in segs} == {"7"}
    assert [s["title"] for s in m["sections"]] == ["Loops"]
    async with session_maker() as db:
        page = (await db.execute(
            select(DocumentPage).where(DocumentPage.audiobook_id == uuid.UUID(ab_id))
        )).scalar_one()
    assert page.printed_page_number == 7 and page.legibility == "partly_unclear"
