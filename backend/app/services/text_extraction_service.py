"""Text extraction for RAG.

Priority:
1) Existing FileExtraction row with non-empty text (e.g. written by teammate OCR).
2) Born-digital extraction using the existing audiobook extractor.
3) Teammate OCR service (exact contract) when the document is scanned / empty.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.file import File
from app.models.file_extraction import FileExtraction
from app.services.storage import get_storage
from app.services.structure_extraction import ExtractionError, extract_structure

logger = logging.getLogger("educonnect.extraction")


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
    book = extract_structure(data, mime_type)
    parts: list[str] = []
    for page in book.pages:
        text = (page.text or "").strip()
        if text:
            parts.append(text)
    return "\n\n".join(parts).strip(), book.status == "needs_ocr"


async def _try_ocr(data: bytes, mime_type: str) -> str:
    """Call teammate OCR service if present. Returns "" when unavailable/empty."""
    try:
        from app.services.ocr_service import extract_text as ocr_extract_text
    except ImportError:
        return ""

    try:
        result = await ocr_extract_text(data=data, mime_type=mime_type)
    except (ImportError, RuntimeError) as exc:
        # pytesseract/poppler missing or OCR runtime unavailable
        logger.warning("OCR unavailable; falling back to born-digital extraction: %s", exc)
        return ""
    except Exception:
        logger.exception("OCR failed; falling back to born-digital extraction")
        return ""

    return (result or "").strip() if isinstance(result, str) else ""


async def get_or_extract_text(db: AsyncSession, file_id: uuid.UUID) -> str:
    existing = await db.get(FileExtraction, file_id)
    if existing is not None and (existing.extracted_text or "").strip():
        return existing.extracted_text or ""

    file = await db.get(File, file_id)
    if file is None:
        raise ExtractionUnavailableError("extraction unavailable")

    data = await _read_file_bytes(file)

    # Born-digital text first: fast and exact. OCR only for scanned/empty
    # documents (running OCR on a 300-page text PDF per request is very slow).
    needs_ocr = True
    try:
        text, needs_ocr = await asyncio.to_thread(_extract_born_digital_sync, data, file.mime_type)
    except ExtractionError:
        text = ""
    except Exception:
        logger.exception("Born-digital extraction failed for file %s", file_id)
        text = ""

    if needs_ocr or not text:
        ocr_text = await _try_ocr(data, file.mime_type)
        if len(ocr_text) > len(text):
            text = ocr_text

    cleaned = (text or "").strip()

    row = existing or FileExtraction(file_id=file_id)
    row.extracted_text = cleaned
    row.language = "en"
    row.char_count = len(cleaned)
    db.add(row)
    await db.commit()
    await db.refresh(row)

    if not cleaned:
        raise ExtractionUnavailableError("extraction unavailable")
    return cleaned
