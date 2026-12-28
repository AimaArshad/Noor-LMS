"""AI summaries of documents and audiobook chapters (cached in ``document_summaries``).

Flow
----
1. ``request_summary`` (inside the HTTP request): checks access-independent
   preconditions (text available, an LLM configured, budget), then returns
   the cached row or a ``pending`` row.
2. ``run_summary_job`` (FastAPI background task, own DB session) generates
   the text and marks the row ``ready`` or ``failed``. Clients poll GET.

Long documents are summarized map-reduce style: each part is condensed,
then the partial summaries are combined. The part size follows the
preferred provider's context (Gemini takes whole books in one call; Groq's
free tier needs ~20k-character parts).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import File, User
from app.models.document_summary import DocumentSummary
from app.services.llm_service import (
    LLMError,
    LLMRouter,
    LLMUnavailableError,
    ensure_budget,
    estimate_tokens,
    record_usage,
)
from app.services.study_service import SPEECH_STYLE, _INJECTION_GUARD, section_text, to_speakable
from app.services.text_extraction_service import ExtractionUnavailableError, get_or_extract_text

logger = logging.getLogger("educonnect.summary")

#: A pending row older than this is considered abandoned (e.g. server restart).
_STALE_AFTER = timedelta(minutes=10)
_PROMPT_OVERHEAD = 2_500
_MAP_CONCURRENCY = 2
_MAX_PARTS = 60

MODE_INSTRUCTIONS: dict[str, tuple[str, int]] = {
    "brief": (
        "Write a short spoken summary of about 150 to 250 words covering the main ideas, "
        "in the order the material presents them.",
        700,
    ),
    "detailed": (
        "Write a detailed study summary of about 600 to 1000 words. Go topic by topic in the "
        "order of the material. For each topic explain the key ideas, definitions and examples. "
        "Start each topic with a short spoken heading such as 'Topic one: Motion.'",
        2000,
    ),
    "exam": (
        "Write exam revision notes. First, the key definitions. Second, the most important "
        "facts and formulas, with formulas spelled out in words. Third, common mistakes to avoid. "
        "Finally, five likely exam questions, each followed by a short model answer. "
        "Number every point in words, for example 'Point one'.",
        2000,
    ),
}


def scope_for(section_id: uuid.UUID | None) -> str:
    return f"section:{section_id}" if section_id else "document"


def _system_prompt() -> str:
    return "You are a study assistant that creates summaries for exam preparation. " + SPEECH_STYLE + " " + _INJECTION_GUARD


def split_for_llm(text: str, size: int) -> list[str]:
    """Split ``text`` into parts of at most ``size`` characters at paragraph/sentence/space breaks."""
    text = text.strip()
    size = max(1_000, size)
    parts: list[str] = []
    while len(text) > size:
        window = text[:size]
        cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("\n"))
        if cut < size // 2:
            cut = window.rfind(" ")
        if cut < size // 2:
            cut = size
        parts.append(text[: cut + 1].strip())
        text = text[cut + 1 :].strip()
    if text:
        parts.append(text)
    return parts


# ------------------------------------------------------------------ #
# Generation
# ------------------------------------------------------------------ #
async def _llm(router: LLMRouter, redis: Any, user_id: uuid.UUID, prompt: str, max_tokens: int) -> tuple[str, str]:  # noqa: ANN401
    system = _system_prompt()
    await ensure_budget(redis, user_id, estimate_tokens(system, prompt) + max_tokens)
    result = await router.complete(
        "summary", system, prompt, max_tokens=max_tokens, temperature=0.3, redis=redis, user_id=user_id
    )
    await record_usage(redis, user_id, result.tokens)
    return result.text, result.provider


async def generate_summary_text(
    router: LLMRouter,
    redis: Any,  # noqa: ANN401
    user_id: uuid.UUID,
    title: str,
    source: str,
    mode: str,
) -> tuple[str, str]:
    """Return ``(summary, provider)`` for ``source``. Map-reduce when it is too long."""
    instruction, max_tokens = MODE_INSTRUCTIONS[mode]
    limit = router.max_input_chars("summary")
    if limit <= 0:
        raise LLMUnavailableError(
            "No AI provider is configured. Set GROQ_API_KEY or GEMINI_API_KEY on the server."
        )
    part_size = max(4_000, limit - _PROMPT_OVERHEAD)

    def final_prompt(material: str, note: str = "") -> str:
        return (
            f"Document title: {title}\n{note}"
            f"<material>\n{material}\n</material>\n\n{instruction}"
        )

    if len(source) <= part_size:
        try:
            text, provider = await _llm(router, redis, user_id, final_prompt(source), max_tokens)
            return to_speakable(text), provider
        except LLMUnavailableError:
            # The preferred provider failed; retry in parts small enough for the others.
            smaller = router.min_input_chars("summary") - _PROMPT_OVERHEAD
            if smaller >= part_size or smaller < 2_000:
                raise
            part_size = smaller

    parts = split_for_llm(source, part_size)
    if len(parts) > _MAX_PARTS:
        # Very long book: summarize evenly spread parts (keeps cost and time bounded).
        step = len(parts) / _MAX_PARTS
        parts = [parts[int(i * step)] for i in range(_MAX_PARTS)]

    sem = asyncio.Semaphore(_MAP_CONCURRENCY)
    providers: list[str] = []

    async def condense(i: int, part: str) -> str:
        async with sem:
            prompt = (
                f"Document title: {title}\nThis is part {i + 1} of {len(parts)}.\n"
                f"<material>\n{part}\n</material>\n\n"
                "Condense this part into plain-text study notes of at most 250 words. Keep every "
                "key definition, fact, formula (in words), date, name and example."
            )
            text, provider = await _llm(router, redis, user_id, prompt, 500)
            providers.append(provider)
            return text

    notes = await asyncio.gather(*(condense(i, p) for i, p in enumerate(parts)))
    combined = "\n\n".join(f"Part {i + 1} notes:\n{n}" for i, n in enumerate(notes))
    # Partial notes too long for one call: condense them again (one more level).
    while len(combined) > part_size:
        groups = split_for_llm(combined, part_size)
        notes = await asyncio.gather(*(condense(i, g) for i, g in enumerate(groups)))
        combined = "\n\n".join(notes)

    text, provider = await _llm(
        router,
        redis,
        user_id,
        final_prompt(combined, "The material below is a set of notes covering the whole document.\n"),
        max_tokens,
    )
    return to_speakable(text), provider


# ------------------------------------------------------------------ #
# Request / job
# ------------------------------------------------------------------ #
async def get_summary(
    db: AsyncSession, file_id: uuid.UUID, mode: str, section_id: uuid.UUID | None
) -> DocumentSummary | None:
    return await db.scalar(
        select(DocumentSummary).where(
            DocumentSummary.file_id == file_id,
            DocumentSummary.scope == scope_for(section_id),
            DocumentSummary.mode == mode,
        )
    )


def _is_stale(row: DocumentSummary) -> bool:
    updated = row.updated_at
    if updated is None:
        return True
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    return datetime.now(UTC) - updated > _STALE_AFTER


async def load_source(
    db: AsyncSession, file: File, section_id: uuid.UUID | None
) -> tuple[str, str]:
    """``(title, text)`` to summarize. Raises ExtractionUnavailableError / 404."""
    if section_id is not None:
        return await section_text(db, file.id, section_id)
    return file.original_name, await get_or_extract_text(db, file.id)


async def request_summary(
    db: AsyncSession,
    redis: Any,  # noqa: ANN401
    router: LLMRouter,
    user: User,
    file: File,
    mode: str,
    section_id: uuid.UUID | None,
    *,
    refresh: bool = False,
) -> tuple[DocumentSummary, bool]:
    """Return ``(row, start_job)``; ``start_job`` means a background job must run.

    Raises:
        ExtractionUnavailableError, HTTPException 404 (section), LLMUnavailableError,
        LlmBudgetExceededError.
    """
    user_id = user.id  # read before any commit expires the ORM instance
    row = await get_summary(db, file.id, mode, section_id)
    if row is not None and not refresh:
        if row.status == "ready":
            return row, False
        if row.status == "pending" and not _is_stale(row):
            return row, False

    title, source = await load_source(db, file, section_id)  # 422 before any LLM call
    if not router.is_available("summary"):
        raise LLMUnavailableError(
            "No AI provider is configured. Set GROQ_API_KEY or GEMINI_API_KEY on the server."
        )
    await ensure_budget(redis, user_id, estimate_tokens(source[:200_000]) // 2 + 1_000)

    if row is None:
        row = DocumentSummary(file_id=file.id, scope=scope_for(section_id), mode=mode)
        db.add(row)
    row.status = "pending"
    row.title = title[:512]
    row.content = None
    row.error = None
    row.provider = None
    row.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(row)
    return row, True


async def run_summary_job(
    session_factory: async_sessionmaker[AsyncSession],
    redis: Any,  # noqa: ANN401
    router: LLMRouter,
    user_id: uuid.UUID,
    summary_id: uuid.UUID,
) -> None:
    """Generate the summary text and store it (never raises)."""
    async with session_factory() as db:
        row = await db.get(DocumentSummary, summary_id)
        if row is None:
            return
        try:
            file = await db.get(File, row.file_id)
            if file is None:
                raise ExtractionUnavailableError("extraction unavailable")
            section_id = uuid.UUID(row.scope.split(":", 1)[1]) if row.scope.startswith("section:") else None
            title, source = await load_source(db, file, section_id)
            content, provider = await generate_summary_text(router, redis, user_id, title, source, row.mode)
            row.content = content
            row.provider = provider
            row.status = "ready"
            row.error = None
        except ExtractionUnavailableError:
            row.status, row.error = "failed", "extraction unavailable"
        except LLMError as exc:
            row.status, row.error = "failed", str(exc)
        except Exception:  # noqa: BLE001 - background job: record, never crash the worker
            logger.exception("Summary job %s failed", summary_id)
            row.status, row.error = "failed", "The summary could not be created."
        try:
            await db.commit()
        except Exception:  # noqa: BLE001
            logger.exception("Could not save summary %s", summary_id)
            await db.rollback()
