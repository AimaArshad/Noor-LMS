"""Text extraction for RAG.

Priority:
1) Existing FileExtraction row with non-empty text (e.g. written by teammate OCR).
2) Born-digital extraction using the existing audiobook extractor.
3) Teammate OCR service (exact contract) when the document is scanned / empty.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.file import File
from app.models.file_extraction import FileExtraction
from app.services.storage import get_storage
from app.services.structure_extraction import ExtractionError, extract_structure

logger = logging.getLogger("educonnect.extraction")

#: Born-digital text shorter than this is treated as "empty" and OCR is tried.
MIN_USEFUL_CHARS = 40


class ExtractionUnavailableError(Exception):
    """Raised when no usable text can be extracted for a file."""


async def _read_file_bytes(file: File) -> bytes:
    storage = get_storage(file.storage_backend)
    chunks: list[bytes] = []
    async for chunk in storage.open(file.path):
        chunks.append(chunk)
    return b"".join(chunks)


def _extract_born_digital_sync(data: bytes, mime_type: str) -> tuple[str, bool]:
    """Blocking born-digital extraction (run in a thread).

    Returns ``(text, needs_ocr)``; ``needs_ocr`` is True for scanned PDFs whose
    pages mostly have no text layer.
    """
    try:
        book = extract_structure(data, mime_type)
    except ExtractionError:
        # The audiobook extractor rejects documents under ~200 characters; a short
        # plain-text note is still perfectly good study material.
        if mime_type == "text/plain":
            for encoding in ("utf-8-sig", "utf-16", "cp1252"):
                try:
                    note = data.decode(encoding).strip()
                except UnicodeError:
                    continue
                if len(note) >= MIN_USEFUL_CHARS:
                    return note, False
                break
        raise
    parts: list[str] = []
    for page in book.pages:
        text = (page.text or "").strip()
        if text:
            parts.append(text)
    return "\n\n".join(parts).strip(), book.status == "needs_ocr"


async def _try_ocr(data: bytes, mime_type: str) -> str:
    """Call the teammate's OCR service (contract: ``extract_text(data, mime_type) -> str``).

    The function may be sync or async. Returns "" when OCR is missing, fails or
    finds nothing. This is the ONLY place that touches ``ocr_service``: if the
    teammate's name or signature differs, adapt just this call.
    """
    try:
        from app.services import ocr_service
    except ImportError:
        logger.warning("OCR service not installed; using born-digital text only")
        return ""

    try:
        func = ocr_service.extract_text
        if inspect.iscoroutinefunction(func):
            result = await func(data, mime_type)
        else:
            result = await asyncio.to_thread(func, data, mime_type)
            if inspect.isawaitable(result):
                result = await result
    except (ImportError, RuntimeError) as exc:
        # pytesseract / poppler missing or OCR runtime unavailable
        logger.warning("OCR unavailable; falling back to born-digital text: %s", exc)
        return ""
    except Exception:  # noqa: BLE001 - OCR must never take the request down
        logger.exception("OCR failed; falling back to born-digital text")
        return ""

    return result.strip() if isinstance(result, str) else ""


async def _save_extraction(db: AsyncSession, file_id: uuid.UUID, text: str) -> None:
    """Insert or update the row (safe when two requests extract the same file)."""
    stmt = pg_insert(FileExtraction).values(
        file_id=file_id, extracted_text=text, language="en", char_count=len(text)
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[FileExtraction.file_id],
        set_={"extracted_text": text, "language": "en", "char_count": len(text)},
    )
    await db.execute(stmt)
    await db.commit()


async def get_or_extract_text(db: AsyncSession, file_id: uuid.UUID) -> str:
    existing = await db.get(FileExtraction, file_id)
    if existing is not None and (existing.extracted_text or "").strip():
        return existing.extracted_text or ""

    file = await db.get(File, file_id)
    if file is None:
        raise ExtractionUnavailableError("extraction unavailable")

    data = await _read_file_bytes(file)
    mime_type = file.mime_type

    # Born-digital text first: fast and exact. OCR only for scanned / near-empty
    # documents (running OCR on a 300-page text PDF per request is very slow).
    needs_ocr = True
    try:
        text, needs_ocr = await asyncio.to_thread(_extract_born_digital_sync, data, mime_type)
    except ExtractionError:
        text = ""
    except Exception:  # noqa: BLE001
        logger.exception("Born-digital extraction failed for file %s", file_id)
        text = ""

    if needs_ocr or len(text) < MIN_USEFUL_CHARS:
        ocr_text = await _try_ocr(data, mime_type)
        if len(ocr_text) > len(text):
            text = ocr_text

    cleaned = (text or "").strip()
    await _save_extraction(db, file_id, cleaned)  # empty row too: a later call retries
    if not cleaned:
        raise ExtractionUnavailableError("extraction unavailable")
    return cleaned


# ------------------------------------------------------------------ #
# Chapters
# ------------------------------------------------------------------ #
class ChapterNotFoundError(Exception):
    """The document has no chapter with that number (HTTP 404)."""


async def get_chapter_text(db: AsyncSession, file_id: uuid.UUID, chapter_number: int) -> str:
    """Text of chapter ``chapter_number`` (a top-level audiobook section).

    Uses the same mapping as the voice "go to chapter N" command: the level-1
    section whose ``number`` equals ``chapter_number`` in the file's audiobook.
    """
    from fastapi import HTTPException

    from app.models import Audiobook, AudiobookSection
    from app.services.study_service import section_text

    section_id = await db.scalar(
        select(AudiobookSection.id)
        .join(Audiobook, Audiobook.id == AudiobookSection.audiobook_id)
        .where(
            Audiobook.file_id == file_id,
            AudiobookSection.level == 1,
            AudiobookSection.number == chapter_number,
        )
        .limit(1)
    )
    if section_id is None:
        raise ChapterNotFoundError("chapter not found")
    try:
        _title, body = await section_text(db, file_id, section_id)
    except HTTPException as exc:
        raise ChapterNotFoundError("chapter not found") from exc
    return body
