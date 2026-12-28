"""Chunking of extracted text (size, overlap, replace-on-rechunk)."""

from __future__ import annotations

from sqlalchemy import func, select

from app.models.document_chunk import DocumentChunk
from app.models.file import File
from app.models.file_extraction import FileExtraction
from app.services.chunk_service import CHUNK_OVERLAP, CHUNK_SIZE, _split_text, chunk_file_text

WORDS = " ".join(f"word{i}" for i in range(600))  # ~4 000 characters


def test_split_respects_size_and_overlap() -> None:
    parts = _split_text(WORDS)
    assert len(parts) > 3
    assert all(len(p) <= CHUNK_SIZE for p in parts)
    # consecutive chunks share some text (overlap) and never split a word
    for a, b in zip(parts, parts[1:], strict=False):
        assert set(a.split()[-3:]) & set(b.split()[:25])
    assert all(not p.startswith(" ") and not p.endswith(" ") for p in parts)
    assert CHUNK_OVERLAP > 0


def test_split_is_deterministic_and_handles_empty() -> None:
    assert _split_text(WORDS) == _split_text(WORDS)
    assert _split_text("   \n ") == []
    assert _split_text("short text") == ["short text"]


async def _file_with_text(db, text: str) -> File:  # noqa: ANN001
    f = File(
        uploader_id=None, original_name="a.txt", stored_name="a.txt", mime_type="text/plain",
        size_bytes=len(text), path="a.txt", storage_backend="local",
    )
    db.add(f)
    await db.flush()
    db.add(FileExtraction(file_id=f.id, extracted_text=text, language="en", char_count=len(text)))
    await db.commit()
    return f


async def test_rechunk_replaces_old_rows_without_duplicates(session_maker) -> None:  # noqa: ANN001
    async with session_maker() as db:
        f = await _file_with_text(db, WORDS)
        first = await chunk_file_text(db, f.id)
        second = await chunk_file_text(db, f.id)
        assert [c.chunk_index for c in second] == list(range(len(second)))
        assert len(first) == len(second)
        total = await db.scalar(
            select(func.count()).select_from(DocumentChunk).where(DocumentChunk.file_id == f.id)
        )
        assert total == len(second)
        distinct = await db.scalar(
            select(func.count(func.distinct(DocumentChunk.chunk_index))).where(DocumentChunk.file_id == f.id)
        )
        assert distinct == total
