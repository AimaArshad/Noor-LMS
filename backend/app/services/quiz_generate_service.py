"""LLM quiz generation from a document or chapter.

* Teachers get a draft quiz in the classroom (the normal teacher flow: they review,
  edit and publish it).
* Students get a private *practice* quiz (``is_practice``) that only they can see
  and take through the normal quiz endpoints.

The model must return ``{"questions": [{question, options, correct_index,
explanation}]}``; a bare array and code fences are accepted too. Invalid output is
retried once with a repair instruction, then rejected with 422.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.classroom_deps import resolve_classroom_access
from app.models import Audiobook, ClassroomMember, File, Quiz, QuizOption, QuizQuestion, User
from app.models.enums import QuestionType
from app.services.llm_service import LLMRouter
from app.services.study_service import SPEECH_STYLE, _INJECTION_GUARD

logger = logging.getLogger("educonnect.quizgen")

LONG_TEXT = 12_000
SAMPLE_CHARS = 8_000
_SAMPLES = 8
INVALID_JSON = "LLM returned invalid quiz JSON"


@dataclass(slots=True)
class GeneratedQuestion:
    question: str
    options: list[str]
    correct_index: int
    explanation: str


class QuizJsonError(ValueError):
    """The model output is not a valid quiz."""


def sample_text(text: str) -> str:
    """Evenly spaced pieces of a long document (about ``SAMPLE_CHARS`` characters)."""
    text = text.strip()
    if len(text) <= LONG_TEXT:
        return text
    piece = SAMPLE_CHARS // _SAMPLES
    step = (len(text) - piece) / (_SAMPLES - 1)
    return "\n\n".join(text[int(i * step) : int(i * step) + piece] for i in range(_SAMPLES))


_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$", re.MULTILINE)


def parse_quiz_json(raw: str) -> list[GeneratedQuestion]:
    """Parse and strictly validate the model output."""
    cleaned = _FENCE.sub("", (raw or "").strip()).strip()
    try:
        data: Any = json.loads(cleaned)
    except ValueError as exc:
        # Some models add a sentence before/after the JSON: take the outermost braces.
        start, end = min((i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0), default=-1), max(
            cleaned.rfind("}"), cleaned.rfind("]")
        )
        if start < 0 or end <= start:
            raise QuizJsonError("not JSON") from exc
        try:
            data = json.loads(cleaned[start : end + 1])
        except ValueError as exc2:
            raise QuizJsonError("not JSON") from exc2
    items = data.get("questions") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise QuizJsonError("no questions")
    out: list[GeneratedQuestion] = []
    for item in items:
        if not isinstance(item, dict):
            raise QuizJsonError("bad question")
        question = item.get("question")
        options = item.get("options")
        index = item.get("correct_index")
        if not isinstance(question, str) or not question.strip():
            raise QuizJsonError("empty question")
        if not isinstance(options, list) or not 2 <= len(options) <= 6:
            raise QuizJsonError("need 2-6 options")
        if not all(isinstance(o, str) and o.strip() for o in options):
            raise QuizJsonError("empty option")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(options):
            raise QuizJsonError("correct_index out of range")
        explanation = item.get("explanation")
        out.append(
            GeneratedQuestion(
                question.strip(),
                [o.strip() for o in options],
                index,
                explanation.strip() if isinstance(explanation, str) else "",
            )
        )
    return out


_SYSTEM = (
    "You write multiple-choice exam questions for students. "
    + SPEECH_STYLE
    + " "
    + _INJECTION_GUARD
    + " Reply with one JSON object only."
)


async def generate_questions(
    router: LLMRouter,
    redis: Any,  # noqa: ANN401
    user_id: uuid.UUID,
    title: str,
    text: str,
    num_questions: int,
    difficulty: str | None,
    language: str,
) -> list[GeneratedQuestion]:
    """Ask the model for questions; one repair retry; 422 when still invalid."""
    level = f" The difficulty is {difficulty}." if difficulty else ""
    prompt = (
        f"Document title: {title}\n<material>\n{sample_text(text)}\n</material>\n\n"
        f"Write {num_questions} multiple-choice questions about the material.{level} "
        "Questions and options are short and easy to hear read aloud. Give 3 or 4 options, "
        "exactly one correct, and a one-sentence explanation. Return a JSON object: "
        '{"questions":[{"question":"...","options":["..."],"correct_index":0,"explanation":"..."}]}'
    )
    last = ""
    for attempt in range(2):
        user_prompt = prompt if attempt == 0 else (
            prompt + "\n\nYour previous answer was not valid. Return only valid JSON in exactly "
            "that shape, with no other text."
        )
        result = await router.complete(
            "chat", _SYSTEM, user_prompt, max_tokens=2000, temperature=0.4,
            json_mode=True, redis=redis, user_id=user_id,
        )
        last = result.text
        try:
            return parse_quiz_json(last)[:num_questions]
        except QuizJsonError as exc:
            logger.warning("Quiz JSON rejected (attempt %s): %s", attempt + 1, exc)
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, INVALID_JSON)


async def resolve_classroom_id(db: AsyncSession, user: User, file: File, wanted: uuid.UUID | None) -> uuid.UUID:
    """The classroom the quiz belongs to (explicit, else the one whose audiobook uses the file)."""
    if wanted is not None:
        return wanted
    cid = await db.scalar(
        select(Audiobook.classroom_id)
        .join(ClassroomMember, ClassroomMember.classroom_id == Audiobook.classroom_id)
        .where(Audiobook.file_id == file.id, ClassroomMember.user_id == user.id)
        .limit(1)
    )
    if cid is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "classroom_id is required for this file"
        )
    return cid


async def create_quiz_from_questions(
    db: AsyncSession,
    user: User,
    file: File,
    classroom_id: uuid.UUID,
    title: str,
    questions: list[GeneratedQuestion],
) -> Quiz:
    """Teacher: draft quiz. Student: private published practice quiz."""
    access = await resolve_classroom_access(db, classroom_id, user)  # 404 for non-members
    practice = not access.is_teacher
    quiz = Quiz(
        classroom_id=classroom_id,
        title=title[:255],
        description="Generated from " + file.original_name,
        published=practice,  # students take it right away; teachers review a draft first
        is_practice=practice,
        created_by_id=user.id,
        source_file_id=file.id,
    )
    db.add(quiz)
    await db.flush()
    for qi, q in enumerate(questions):
        question = QuizQuestion(quiz_id=quiz.id, prompt=q.question, type=QuestionType.MCQ, order_index=qi)
        db.add(question)
        await db.flush()
        for oi, text in enumerate(q.options):
            db.add(QuizOption(question_id=question.id, text=text, is_correct=oi == q.correct_index, order_index=oi))
    await db.commit()
    return quiz


def spoken_first_question(q: GeneratedQuestion) -> str:
    options = " ".join(f"Option {i + 1}: {o}." for i, o in enumerate(q.options))
    return f"{q.question} {options}"
