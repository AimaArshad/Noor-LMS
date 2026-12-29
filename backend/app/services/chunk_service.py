"""Chunk extracted file text for RAG."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document_chunk import DocumentChunk
from app.services.text_extraction_service import get_or_extract_text

logger = logging.getLogger("educonnect.chunks")

CHUNK_SIZE = 800
CHUNK_OVERLAP = 100
_MAX_EMBED_CHUNKS = 400


def _split_text(text: str, *, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    normalized = " ".join(text.split()).strip()
    if not normalized:
        return []

    chunks: list[str] = []
    start = 0
    n = len(normalized)
    # defensive guards
    size = max(1, size)
    overlap = max(0, min(overlap, size - 1))

    while start < n:
        end = min(n, start + size)
        if end < n:
            # prefer a word boundary near the end of the window
            ws = normalized.rfind(" ", start + max(1, size // 2), end)
            if ws > start:
                end = ws
        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        next_start = end - overlap
        if next_start <= start:
            next_start = end
        start = next_start

    return chunks


async def chunk_file_text(db: AsyncSession, file_id: uuid.UUID) -> list[DocumentChunk]:
    """(Re)build the chunks of a file from its extracted text.

    Raises:
        ExtractionUnavailableError: the file has no extractable text.
    """
    text_ = await get_or_extract_text(db, file_id)
    parts = _split_text(text_)

    await db.execute(delete(DocumentChunk).where(DocumentChunk.file_id == file_id))

    # Core INSERT naming only the real columns: ``embedding`` is omitted, so this works on a
    # database without pgvector (where that column does not exist). The ORM would list every
    # mapped column in a bulk insert and fail there.
    if parts:
        await db.execute(
            insert(DocumentChunk.__table__),
            [{"file_id": file_id, "chunk_index": i, "content": part} for i, part in enumerate(parts)],
        )
    await db.commit()

    rows = (
        await db.scalars(
            select(DocumentChunk).where(DocumentChunk.file_id == file_id).order_by(DocumentChunk.chunk_index)
        )
    ).all()
    return list(rows)


async def ensure_chunks(db: AsyncSession, file_id: uuid.UUID) -> int:
    """Chunk the file once (lazily); returns the number of chunks.

    Raises:
        ExtractionUnavailableError: the file has no extractable text.
    """
    count = await db.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.file_id == file_id)
    )
    if count:
        return int(count)
    rows = await chunk_file_text(db, file_id)
    await _embed_best_effort(db, rows)
    return len(rows)


async def _embed_best_effort(db: AsyncSession, rows: list[DocumentChunk]) -> None:
    """Store embeddings when an embedding model is configured (else keyword search only)."""
    from app.core.config import settings

    if not (settings.OLLAMA_ENABLED and settings.OLLAMA_EMBED_MODEL) or not rows:
        return
    from app.services.llm_service import get_llm_router

    router = get_llm_router()
    try:
        for row in rows[:_MAX_EMBED_CHUNKS]:
            vec = await router.embed(row.content)
            if vec is None:
                return
            literal = "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
            await db.execute(
                text("UPDATE document_chunks SET embedding = CAST(:v AS vector) WHERE id = :id"),
                {"v": literal, "id": row.id},
            )
        await db.commit()
    except Exception:  # noqa: BLE001 - pgvector missing etc.: keyword search still works
        logger.warning("Could not store chunk embeddings; keyword search only", exc_info=True)
        await db.rollback()
