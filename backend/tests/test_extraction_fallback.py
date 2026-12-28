"""Text extraction: stored text first, then born-digital, then OCR (all optional)."""

from __future__ import annotations

import logging
import sys
import types

import pytest

import app.services.text_extraction_service as extraction_mod
from app.models.file import File
from app.models.file_extraction import FileExtraction
from app.services.text_extraction_service import ExtractionUnavailableError, get_or_extract_text

TXT = (
    b"Hello world. This is a born-digital text file for extraction fallback. "
    b"It contains enough readable content to pass the minimum-length guard."
)


class FakeStorage:
    name = "local"

    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.opened = 0

    async def open(self, _key, start=0, end=None):  # noqa: ANN001, ANN201
        self.opened += 1
        yield self.payload


def _use_storage(monkeypatch, payload: bytes) -> FakeStorage:  # noqa: ANN001
    storage = FakeStorage(payload)
    monkeypatch.setattr(extraction_mod, "get_storage", lambda backend="local": storage)
    return storage


async def _make_file(db, name: str, mime: str, size: int = 10) -> File:  # noqa: ANN001
    f = File(
        uploader_id=None, original_name=name, stored_name=name, mime_type=mime,
        size_bytes=size, path=name, storage_backend="local",
    )
    db.add(f)
    await db.commit()
    await db.refresh(f)
    return f


def _ocr_missing(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setitem(sys.modules, "app.services.ocr_service", None)


async def test_existing_extraction_skips_storage(session_maker, monkeypatch) -> None:  # noqa: ANN001
    storage = _use_storage(monkeypatch, b"")
    async with session_maker() as db:
        f = await _make_file(db, "note.txt", "text/plain")
        db.add(FileExtraction(file_id=f.id, extracted_text="already extracted", language="en", char_count=17))
        await db.commit()
        assert await get_or_extract_text(db, f.id) == "already extracted"
    assert storage.opened == 0


async def test_born_digital_works_without_ocr(session_maker, monkeypatch) -> None:  # noqa: ANN001
    _ocr_missing(monkeypatch)
    _use_storage(monkeypatch, TXT)
    async with session_maker() as db:
        f = await _make_file(db, "hello.txt", "text/plain", len(TXT))
        assert "Hello world" in await get_or_extract_text(db, f.id)
        row = await db.get(FileExtraction, f.id)
        assert row is not None and row.char_count > 0 and row.language == "en"


async def test_second_call_does_not_read_storage(session_maker, monkeypatch) -> None:  # noqa: ANN001
    _ocr_missing(monkeypatch)
    storage = _use_storage(monkeypatch, TXT)
    async with session_maker() as db:
        f = await _make_file(db, "hello.txt", "text/plain", len(TXT))
        first = await get_or_extract_text(db, f.id)
        second = await get_or_extract_text(db, f.id)
    assert first == second
    assert storage.opened == 1


async def test_scanned_file_without_ocr_is_unavailable_and_warns(  # noqa: ANN001
    session_maker, monkeypatch, caplog
) -> None:
    _ocr_missing(monkeypatch)
    _use_storage(monkeypatch, b"%PDF-1.4\n%garbage\n")
    async with session_maker() as db:
        f = await _make_file(db, "scan.pdf", "application/pdf")
        with caplog.at_level(logging.WARNING, logger="educonnect.extraction"):
            with pytest.raises(ExtractionUnavailableError):
                await get_or_extract_text(db, f.id)
        row = await db.get(FileExtraction, f.id)
        assert row is not None and row.char_count == 0
    assert any("OCR" in r.message for r in caplog.records)


def _fake_ocr(monkeypatch, func) -> None:  # noqa: ANN001
    module = types.ModuleType("app.services.ocr_service")
    module.extract_text = func
    monkeypatch.setitem(sys.modules, "app.services.ocr_service", module)
    import app.services as services_pkg

    monkeypatch.setattr(services_pkg, "ocr_service", module, raising=False)


async def test_ocr_text_is_used_and_saved(session_maker, monkeypatch) -> None:  # noqa: ANN001
    async def ocr(data: bytes, mime_type: str) -> str:
        return "Text found by OCR in a scanned page."

    _fake_ocr(monkeypatch, ocr)
    _use_storage(monkeypatch, b"%PDF-1.4\n%garbage\n")
    async with session_maker() as db:
        f = await _make_file(db, "scan.pdf", "application/pdf")
        assert await get_or_extract_text(db, f.id) == "Text found by OCR in a scanned page."
        row = await db.get(FileExtraction, f.id)
        assert row is not None and row.extracted_text.startswith("Text found")


async def test_sync_ocr_function_is_supported(session_maker, monkeypatch) -> None:  # noqa: ANN001
    _fake_ocr(monkeypatch, lambda data, mime_type: "Sync OCR text for a scanned page.")
    _use_storage(monkeypatch, b"%PDF-1.4\n%garbage\n")
    async with session_maker() as db:
        f = await _make_file(db, "scan.pdf", "application/pdf")
        assert "Sync OCR" in await get_or_extract_text(db, f.id)


async def test_ocr_runtime_error_falls_through(session_maker, monkeypatch) -> None:  # noqa: ANN001
    async def ocr(data: bytes, mime_type: str) -> str:
        raise RuntimeError("tesseract is not installed")

    _fake_ocr(monkeypatch, ocr)
    _use_storage(monkeypatch, b"%PDF-1.4\n%garbage\n")
    async with session_maker() as db:
        f = await _make_file(db, "scan.pdf", "application/pdf")
        with pytest.raises(ExtractionUnavailableError):
            await get_or_extract_text(db, f.id)


async def test_missing_file_is_unavailable(session_maker) -> None:  # noqa: ANN001
    import uuid

    async with session_maker() as db:
        with pytest.raises(ExtractionUnavailableError):
            await get_or_extract_text(db, uuid.uuid4())
