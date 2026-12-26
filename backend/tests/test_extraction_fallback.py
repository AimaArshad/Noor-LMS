from __future__ import annotations

import uuid

import pytest

from app.models.file import File
from app.models.file_extraction import FileExtraction
from app.services.text_extraction_service import (
    ExtractionUnavailableError,
    get_or_extract_text,
)


@pytest.mark.asyncio
async def test_returns_existing_file_extraction(session_maker) -> None:
    async with session_maker() as db:
        f = File(
            uploader_id=None,
            original_name="note.txt",
            stored_name="note-1.txt",
            mime_type="text/plain",
            size_bytes=5,
            path="note.txt",
            storage_backend="local",
        )
        db.add(f)
        await db.flush()
        db.add(
            FileExtraction(
                file_id=f.id,
                extracted_text="already extracted",
                language="en",
                char_count=17,
            )
        )
        await db.commit()

        text = await get_or_extract_text(db, f.id)
        assert text == "already extracted"


@pytest.mark.asyncio
async def test_ocr_unavailable_falls_back_to_born_digital(session_maker, monkeypatch) -> None:
    # Force OCR path to look unavailable (module missing / import error path)
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "app.services.ocr_service":
            raise ImportError("ocr unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    # Fake storage returns simple text bytes (born-digital TXT fallback)
    import app.services.text_extraction_service as extraction_mod

    payload = (
        b"Hello world. This is a born-digital text file for extraction fallback. "
        b"It contains enough readable content to pass the extractor minimum-length guard "
        b"and should be stored in FileExtraction when OCR is unavailable."
    )

    class FakeStorage:
        name = "local"

        async def open(self, _key, start=0, end=None):
            yield payload

    monkeypatch.setattr(extraction_mod, "get_storage", lambda backend="local": FakeStorage())

    async with session_maker() as db:
        f = File(
            uploader_id=None,
            original_name="hello.txt",
            stored_name="hello-2.txt",
            mime_type="text/plain",
            size_bytes=len(payload),
            path="hello.txt",
            storage_backend="local",
        )
        db.add(f)
        await db.commit()
        await db.refresh(f)

        text = await get_or_extract_text(db, f.id)
        assert "Hello world" in text

        row = await db.get(FileExtraction, f.id)
        assert row is not None
        assert row.char_count is not None and row.char_count > 0
        assert row.language == "en"


@pytest.mark.asyncio
async def test_no_text_raises_extraction_unavailable(session_maker, monkeypatch) -> None:
    # No OCR available
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "app.services.ocr_service":
            raise ImportError("ocr unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    # Storage returns bytes that the born-digital extractor cannot parse into text
    import app.services.text_extraction_service as extraction_mod

    payload = b"%PDF-1.4\n%garbage\n"

    class FakeStorage:
        name = "local"

        async def open(self, _key, start=0, end=None):
            yield payload

    monkeypatch.setattr(extraction_mod, "get_storage", lambda backend="local": FakeStorage())

    async with session_maker() as db:
        f = File(
            uploader_id=None,
            original_name="empty.pdf",
            stored_name="empty.pdf",
            mime_type="application/pdf",
            size_bytes=len(payload),
            path="empty.pdf",
            storage_backend="local",
        )
        db.add(f)
        await db.commit()
        await db.refresh(f)

        with pytest.raises(ExtractionUnavailableError):
            await get_or_extract_text(db, f.id)

        # idempotent/recorded attempt: row exists (may be empty)
        row = await db.get(FileExtraction, f.id)
        assert row is not None
        assert row.char_count == 0
