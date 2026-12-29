"""Voice command resolution: parse text → look up DB → build response.

Responsibilities
----------------
* Parse the transcript with ``voice_parser.parse_command``.
* Resolve book/section targets from the parsed params using the audiobooks
  the caller can access (via ``AudiobookService.list_accessible``).
* Use ``rapidfuzz`` for fuzzy title matching.
* Build a human-readable ``speech`` sentence for screen-reader playback.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Audiobook,
    AudiobookSection,
    AudiobookSegment,
    Classroom,
    ClassroomMember,
    User,
)
from app.models.audiobook_enums import AudiobookStatus, SegmentStatus
from app.schemas.voice import VoiceCommandResponse, VoiceTarget
from app.services.voice_parser import Command, parse_command

logger = logging.getLogger("educonnect.voice_command")

import re

_ORDINALS = ((r"\bfirst\b", "1st"), (r"\bsecond\b", "2nd"), (r"\bthird\b", "3rd"), (r"\bfourth\b", "4th"))


def _norm(s: str) -> str:
    """Lower-case, hyphens/punctuation to spaces, spoken ordinals to digits."""
    t = re.sub(r"[^a-z0-9\s]", " ", s.lower())
    for pat, rep in _ORDINALS:
        t = re.sub(pat, rep, t)
    return re.sub(r"\s+", " ", t).strip()


def _join_hints(book: str | None, cls: str | None) -> str:
    """Join the book and class hints without repeating one inside the other."""
    b, c = (book or "").strip(), (cls or "").strip()
    if b and c and _norm(c) in _norm(b):
        return b
    if b and c and _norm(b) in _norm(c):
        return c
    return " ".join(x for x in (b, c) if x)


# rapidfuzz is optional-soft: if missing, fall back to plain substring
try:
    from rapidfuzz import fuzz as _fuzz

    def _score(a: str, b: str) -> float:
        return _fuzz.token_set_ratio(_norm(a), _norm(b))

except ImportError:  # pragma: no cover
    logger.warning("rapidfuzz not installed; falling back to substring matching")

    def _score(a: str, b: str) -> float:  # type: ignore[misc]
        a_l, b_l = _norm(a), _norm(b)
        if a_l in b_l or b_l in a_l:
            return 90.0
        return 0.0


_FUZZY_THRESHOLD = 60.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _accessible_audiobooks(
    db: AsyncSession, user: User
) -> list[tuple[Audiobook, str]]:
    """Return list of (Audiobook, classroom_name) the user can access."""
    from app.models import UserRole

    if user.role == UserRole.ADMIN:
        stmt = (
            select(Audiobook, Classroom)
            .join(Classroom, Classroom.id == Audiobook.classroom_id)
        )
    else:
        stmt = (
            select(Audiobook, Classroom)
            .join(Classroom, Classroom.id == Audiobook.classroom_id)
            .join(
                ClassroomMember,
                and_(
                    ClassroomMember.classroom_id == Audiobook.classroom_id,
                    ClassroomMember.user_id == user.id,
                ),
            )
        )

    rows = (await db.execute(stmt)).all()
    # the match text covers classroom name, section and subject
    return [
        (
            ab,
            " ".join(
                str(x)
                for x in (c.name, getattr(c, "section", None), getattr(c, "subject", None))
                if x
            ),
        )
        for ab, c in rows
    ]


def _best_book_match(
    hint: str | None,
    class_hint: str | None,
    books: list[tuple[Audiobook, str]],
    pinned_id: uuid.UUID | None,
) -> Audiobook | None:
    """Pick the best matching audiobook.

    Priority:
    1. Pinned audiobook_id (from request body) if supplied.
    2. Fuzzy match on title + classroom_name using hint / class_hint.
    3. If no hint at all and there is exactly one audiobook, return it.
    """
    if pinned_id is not None:
        for ab, _name in books:
            if ab.id == pinned_id:
                return ab
        return None

    if not hint and not class_hint:
        # No hint: single book is unambiguous
        if len(books) == 1:
            return books[0][0]
        return None

    query = _join_hints(hint, class_hint)

    best_ab: Audiobook | None = None
    best_score = _FUZZY_THRESHOLD - 1

    for ab, classroom_name in books:
        candidate = f"{ab.title} {classroom_name}"
        score = _score(query, candidate)
        if score > best_score:
            best_score = score
            best_ab = ab

    return best_ab


async def _resolve_chapter(
    db: AsyncSession, ab: Audiobook, chapter_num: int | None
) -> AudiobookSection | None:
    """Find the level-1 section with the given chapter number."""
    stmt = select(AudiobookSection).where(
        AudiobookSection.audiobook_id == ab.id,
        AudiobookSection.level == 1,
    )
    if chapter_num is not None:
        stmt = stmt.where(AudiobookSection.number == chapter_num)
    stmt = stmt.order_by(AudiobookSection.seq)
    return await db.scalar(stmt)


async def _resolve_topic(
    db: AsyncSession, ab: Audiobook, topic: str
) -> AudiobookSection | None:
    """Find the best matching section by title (all levels)."""
    sections = (
        await db.scalars(
            select(AudiobookSection)
            .where(AudiobookSection.audiobook_id == ab.id)
            .order_by(AudiobookSection.seq)
        )
    ).all()

    best: AudiobookSection | None = None
    best_score = _FUZZY_THRESHOLD - 1

    for sec in sections:
        score = _score(topic, sec.title)
        if score > best_score:
            best_score = score
            best = sec

    return best


# ---------------------------------------------------------------------------
# Study assistant intents
# ---------------------------------------------------------------------------

_MODE_SPEECH = {"brief": "a short summary", "detailed": "a detailed summary", "exam": "exam notes"}


NEED_FILE = "Please open a file or audiobook first."


def _resolve_file(
    books: list[tuple[Audiobook, str]],
    audiobook_id: uuid.UUID | None,
    file_id: uuid.UUID | None,
    book_hint: str | None = None,
) -> tuple[uuid.UUID | None, Audiobook | None]:
    """File to work on: explicit ``file_id``, else the named / open audiobook's file."""
    if file_id is not None:
        ab = next((a for a, _ in books if a.file_id == file_id), None)
        return file_id, ab
    ab = _best_book_match(book_hint, None, books, None if book_hint else audiobook_id)
    return (ab.file_id if ab else None), ab


async def _chapter_or_none(
    db: AsyncSession, ab: Audiobook | None, chapter: int | None
) -> tuple[AudiobookSection | None, str | None]:
    """``(section, error_speech)`` for an optional chapter number."""
    if chapter is None:
        return None, None
    if ab is None:
        return None, "Chapters are available for audiobooks. Open the book first."
    section = await _resolve_chapter(db, ab, chapter)
    if section is None:
        return None, f"I could not find chapter {chapter} in {ab.title}."
    return section, None


def _need_file(intent: str, language: str) -> VoiceCommandResponse:
    return VoiceCommandResponse(
        intent=intent, action="none", target=VoiceTarget(), speech=NEED_FILE, language=language
    )


async def _has_page_index(db: AsyncSession, audiobook_id: uuid.UUID) -> bool:
    """True when the audiobook has OCR/voice-Q&A passages (``document_chunks``)."""
    from app.models.document_chunk import DocumentChunk

    row = await db.execute(
        select(DocumentChunk.id).where(DocumentChunk.audiobook_id == audiobook_id).limit(1)
    )
    return row.first() is not None


async def _summarize_command(
    db: AsyncSession,
    params: dict[str, Any],
    books: list[tuple[Audiobook, str]],
    audiobook_id: uuid.UUID | None,
    file_id: uuid.UUID | None,
    language: str,
) -> VoiceCommandResponse:
    """Tell the client what to summarize; the summary itself comes from /study."""
    mode = params.get("mode") or "brief"
    scope = params.get("scope") or "document"
    target_file, ab = _resolve_file(books, audiobook_id, file_id, params.get("book"))
    if target_file is None:
        return _need_file("summarize", language)
    target = VoiceTarget(audiobook_id=ab.id if ab else None, file_id=target_file, scope=scope)

    what = "this document"
    chapter = params.get("chapter") if scope == "chapter" else None
    if scope == "chapter":
        section, error = await _chapter_or_none(db, ab, chapter)
        if section is None:
            return VoiceCommandResponse(
                intent="summarize",
                action="none",
                target=VoiceTarget(audiobook_id=ab.id if ab else None),
                speech=error or "I could not find that chapter.",
                language=language,
            )
        target.section_seq = section.seq
        what = f"chapter {section.number}" if section.number is not None else section.title
    elif scope == "current":
        what = "the current chapter"
    elif ab is not None:
        what = ab.title

    return VoiceCommandResponse(
        intent="summarize",
        action="summarize_file",
        target=target,
        mode=mode,
        params={"file_id": str(target_file), "chapter": chapter, "style": mode, "language": language},
        language=language,
        speech=f"Preparing {_MODE_SPEECH.get(mode, 'a summary')} of {what}. I will read it when it is ready.",
    )


async def _quiz_command(
    db: AsyncSession,
    params: dict[str, Any],
    books: list[tuple[Audiobook, str]],
    audiobook_id: uuid.UUID | None,
    file_id: uuid.UUID | None,
    language: str,
) -> VoiceCommandResponse:
    target_file, ab = _resolve_file(books, audiobook_id, file_id)
    if target_file is None:
        return _need_file("generate_quiz", language)
    chapter = params.get("chapter")
    section, error = await _chapter_or_none(db, ab, chapter)
    if chapter is not None and section is None:
        return VoiceCommandResponse(
            intent="generate_quiz", action="none", target=VoiceTarget(), speech=error or "", language=language
        )
    count = params.get("num_questions") or 5
    return VoiceCommandResponse(
        intent="generate_quiz",
        action="generate_quiz",
        target=VoiceTarget(audiobook_id=ab.id if ab else None, file_id=target_file),
        params={"file_id": str(target_file), "chapter": chapter, "num_questions": count, "language": language},
        language=language,
        speech=f"Making a quiz with {count} questions. One moment.",
    )


async def _read_summary_command(
    db: AsyncSession,
    params: dict[str, Any],
    books: list[tuple[Audiobook, str]],
    audiobook_id: uuid.UUID | None,
    file_id: uuid.UUID | None,
    language: str,
) -> VoiceCommandResponse:
    target_file, ab = _resolve_file(books, audiobook_id, file_id)
    if target_file is None:
        return _need_file("read_summary", language)
    return VoiceCommandResponse(
        intent="read_summary",
        action="read_summary",
        target=VoiceTarget(audiobook_id=ab.id if ab else None, file_id=target_file),
        mode=params.get("mode"),
        params={
            "file_id": str(target_file),
            "chapter": params.get("chapter"),
            "style": params.get("mode") or "brief",
            "language": language,
        },
        language=language,
        speech="Reading the summary.",
    )


def _ask_command(
    params: dict[str, Any],
    text: str,
    books: list[tuple[Audiobook, str]],
    audiobook_id: uuid.UUID | None,
    file_id: uuid.UUID | None,
    language: str,
) -> VoiceCommandResponse:
    """Hand the question to the client (it calls ``/accessibility/ask-and-speak``).

    No LLM is called here: this endpoint only parses and says what to do next.
    """
    target_file, ab = _resolve_file(books, audiobook_id, file_id)
    target = VoiceTarget(audiobook_id=ab.id if ab else None, file_id=target_file)
    if params.get("awaiting_question"):
        return VoiceCommandResponse(
            intent="ask",
            action="ask_question",
            target=target,
            speech="What is your question?",
            reply_text="What is your question?",
            params={"awaiting_question": True, "file_id": str(target_file) if target_file else None,
                    "language": language},
            language=language,
        )
    question = params.get("question") or text
    return VoiceCommandResponse(
        intent="ask",
        action="ask_question",
        target=target,
        speech="Let me look that up.",
        params={"question": question, "file_id": str(target_file) if target_file else None,
                "chapter": params.get("chapter"), "language": language},
        language=language,
    )


# ---------------------------------------------------------------------------
# Main service function
# ---------------------------------------------------------------------------

async def resolve_voice_command(
    text: str,
    db: AsyncSession,
    user: User,
    audiobook_id: uuid.UUID | None,
    *,
    file_id: uuid.UUID | None = None,
    language: str = "en",
    redis: Any = None,  # noqa: ANN401
    llm: Any = None,  # noqa: ANN401
) -> VoiceCommandResponse:
    """Parse *text*, look up DB, return a structured response (never calls an LLM)."""
    language = language if language in ("en", "ur") else "en"
    response = await _resolve(text, db, user, audiobook_id, file_id, language)
    response.language = language
    return response


async def _resolve(
    text: str,
    db: AsyncSession,
    user: User,
    audiobook_id: uuid.UUID | None,
    file_id: uuid.UUID | None,
    language: str,
) -> VoiceCommandResponse:
    cmd: Command = parse_command(text, language)
    intent = cmd.intent
    params = cmd.params

    books = await _accessible_audiobooks(db, user)

    # --- Intents that don't need a book target ---
    if intent == "help":
        return VoiceCommandResponse(
            intent=intent,
            action="show_help",
            target=VoiceTarget(),
            speech=(
                "Here are some commands you can say: "
                "play, pause, stop, resume, "
                "forward thirty seconds, backward thirty seconds, "
                "go to chapter one, go to page five, "
                "play topic introduction, "
                "next chapter, previous chapter, "
                "where am I, faster, slower. "
                "To study, say: summarize this chapter, summarize the book, "
                "exam notes for chapter two, read the summary, stop reading, "
                "quiz me, make a quiz with five questions, "
                "ask a question, or just ask, for example: what is photosynthesis."
            ),
        )

    if intent == "summarize":
        return await _summarize_command(db, params, books, audiobook_id, file_id, language)

    if intent == "generate_quiz":
        return await _quiz_command(db, params, books, audiobook_id, file_id, language)

    if intent == "read_summary":
        return await _read_summary_command(db, params, books, audiobook_id, file_id, language)

    # Player page (an audiobook is open, no study file): answer from the audiobook's own
    # page index (OCR / voice Q&A). Study tab (file_id given): handled below.
    if (
        intent == "ask"
        and audiobook_id is not None
        and file_id is None
        and await _has_page_index(db, audiobook_id)
    ):
        ab = _best_book_match(None, None, books, audiobook_id)
        if ab is None or not params.get("question"):
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(),
                speech="Open a book first, then ask your question.",
            )
        return VoiceCommandResponse(
            intent=intent,
            action="ask",
            target=VoiceTarget(audiobook_id=ab.id),
            speech="One moment.",
            question=params["question"],
        )

    if intent == "ask":
        return _ask_command(params, text, books, audiobook_id, file_id, language)

    if intent == "stop_speech":
        return VoiceCommandResponse(
            intent=intent, action="stop_speech", target=VoiceTarget(), speech="Okay, stopping."
        )

    if intent == "unknown":
        return VoiceCommandResponse(
            intent=intent,
            action="none",
            target=VoiceTarget(),
            speech="Sorry, I didn't understand that command. Say 'help' for a list of commands.",
        )

    # Simple playback intents (no book needed if audiobook_id supplied)
    if intent in ("play", "pause", "stop", "resume", "where_am_i", "faster", "slower"):
        ab = _best_book_match(None, None, books, audiobook_id)
        target = VoiceTarget(audiobook_id=ab.id if ab else None)
        speech_map = {
            "play": "Playing.",
            "pause": "Paused.",
            "stop": "Stopped.",
            "resume": "Resuming.",
            "where_am_i": "Fetching your current position.",
            "faster": "Speed increased.",
            "slower": "Speed decreased.",
        }
        return VoiceCommandResponse(
            intent=intent,
            action=intent,
            target=target,
            speech=speech_map[intent],
        )

    if intent in ("forward", "backward"):
        ab = _best_book_match(None, None, books, audiobook_id)
        seconds = params.get("seconds", 30)
        direction = "forward" if intent == "forward" else "backward"
        return VoiceCommandResponse(
            intent=intent,
            action=intent,
            target=VoiceTarget(audiobook_id=ab.id if ab else None),
            speech=f"Skipping {direction} {seconds} seconds.",
        )

    if intent in ("next_chapter", "previous_chapter"):
        ab = _best_book_match(None, None, books, audiobook_id)
        label = "next" if intent == "next_chapter" else "previous"
        return VoiceCommandResponse(
            intent=intent,
            action=intent,
            target=VoiceTarget(audiobook_id=ab.id if ab else None),
            speech=f"Going to {label} chapter.",
        )

    # --- Intents that resolve a book + section ---
    if intent == "go_chapter":
        chapter_num = params.get("chapter")
        book_hint = params.get("book")
        class_hint = params.get("class_hint")

        ab = _best_book_match(book_hint, class_hint, books, audiobook_id)
        if ab is None:
            hint_text = _join_hints(book_hint, class_hint) or "the book"
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(),
                speech=f"I could not find {hint_text}. Please open an audiobook first.",
            )

        if ab.status not in (AudiobookStatus.READY, AudiobookStatus.SYNTHESIZING):
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(audiobook_id=ab.id),
                speech=f"The audiobook '{ab.title}' is not ready yet.",
            )

        sec = await _resolve_chapter(db, ab, chapter_num)
        if sec is None:
            ch_label = f"chapter {chapter_num}" if chapter_num else "that chapter"
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(audiobook_id=ab.id),
                speech=f"I could not find {ch_label} in '{ab.title}'.",
            )

        # Check segment readiness
        if sec.first_segment_seq is not None:
            seg = await db.scalar(
                select(AudiobookSegment).where(
                    AudiobookSegment.audiobook_id == ab.id,
                    AudiobookSegment.seq == sec.first_segment_seq,
                )
            )
            if seg is not None and seg.status != SegmentStatus.READY:
                return VoiceCommandResponse(
                    intent=intent,
                    action="none",
                    target=VoiceTarget(audiobook_id=ab.id, section_seq=sec.seq),
                    speech="This chapter is still being prepared.",
                )

        return VoiceCommandResponse(
            intent=intent,
            action="seek_section",
            target=VoiceTarget(
                audiobook_id=ab.id,
                section_seq=sec.seq,
                segment_seq=sec.first_segment_seq,
                page=sec.start_page,
            ),
            speech=f"Going to {sec.title} in '{ab.title}'.",
        )

    if intent == "go_page":
        page_num = params.get("page")
        book_hint = params.get("book")

        ab = _best_book_match(book_hint, None, books, audiobook_id)
        if ab is None:
            hint_text = book_hint or "the book"
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(),
                speech=f"I could not find {hint_text}. Please open an audiobook first.",
            )

        # Find first segment whose page_index matches (0-based = page_num - 1)
        target_page = (page_num - 1) if page_num and page_num > 0 else 0
        seg = await db.scalar(
            select(AudiobookSegment)
            .where(
                AudiobookSegment.audiobook_id == ab.id,
                AudiobookSegment.page_index == target_page,
            )
            .order_by(AudiobookSegment.seq)
        )

        page_label = str(page_num) if page_num else "that page"
        if seg is None:
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(audiobook_id=ab.id),
                speech=f"I could not find page {page_label} in '{ab.title}'.",
            )

        return VoiceCommandResponse(
            intent=intent,
            action="seek_segment",
            target=VoiceTarget(
                audiobook_id=ab.id,
                segment_seq=seg.seq,
                page=target_page,
            ),
            speech=f"Going to page {page_label} in '{ab.title}'.",
        )

    if intent == "play_topic":
        topic = params.get("topic", "")
        book_hint = params.get("book")
        class_hint = params.get("class_hint")

        ab = _best_book_match(book_hint, class_hint, books, audiobook_id)
        if ab is None:
            hint_text = _join_hints(book_hint, class_hint) or "the book"
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(),
                speech=f"I could not find {hint_text}. Please open an audiobook first.",
            )

        sec = await _resolve_topic(db, ab, topic)
        if sec is None:
            return VoiceCommandResponse(
                intent=intent,
                action="none",
                target=VoiceTarget(audiobook_id=ab.id),
                speech=f"I could not find the topic '{topic}' in '{ab.title}'.",
            )

        return VoiceCommandResponse(
            intent=intent,
            action="seek_section",
            target=VoiceTarget(
                audiobook_id=ab.id,
                section_seq=sec.seq,
                segment_seq=sec.first_segment_seq,
                page=sec.start_page,
            ),
            speech=f"Going to '{sec.title}' in '{ab.title}'.",
        )

    # Fallback (should not happen)
    return VoiceCommandResponse(
        intent=intent,
        action="none",
        target=VoiceTarget(),
        speech="Sorry, I could not process that command.",
    )

