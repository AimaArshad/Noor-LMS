"""Quiz and attempt endpoints (two routers, mounted in ``api.py``).

classroom_router  (/classrooms/{classroom_id}/quizzes)
    POST   /                          create with nested questions (classroom teacher)
    GET    /                          list (member; students see published only)

router            (/quizzes)
    GET    /{id}                      read (teacher: answer key; student: no answer key)
    PATCH  /{id}                      update (teacher)
    DELETE /{id}                      delete (teacher)
    POST   /{id}/start                start or resume an attempt (student)
    POST   /{id}/submit               submit the open attempt, auto-graded (student)
    GET    /{id}/my-attempt           own latest attempt + can_start (student)
    GET    /{id}/results              all attempts + statistics (teacher)
    PATCH  /{id}/attempts/{attempt_id}/answers/{question_id}
                                      manual grading of one answer (teacher)
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.classroom_deps import ClassroomMemberAccess, ClassroomTeacherAccess, resolve_classroom_access
from app.core.deps import CurrentUser
from app.core.file_access import require_file_access
from app.core.redis import get_redis
from app.core.quiz_deps import QuizMemberAccess, QuizTeacherAccess
from app.core.rate_limit import limiter
from app.db.session import get_db
from app.schemas.common import Message, Page
from app.schemas.quizzes import (
    AttemptResult,
    AttemptStart,
    AttemptSubmit,
    GradeAnswer,
    MyAttemptRead,
    GeneratedQuestionRead,
    QuizCreate,
    QuizGenerateRequest,
    QuizGenerateResponse,
    QuizRead,
    QuizResults,
    QuizStudentRead,
    QuizSummary,
    QuizUpdate,
)
from app.services import quiz_generate_service
from app.services.llm_service import LLMRouter, get_llm_router
from app.services.quiz_service import QuizService
from app.services.text_extraction_service import get_chapter_text, get_or_extract_text
from app.services.tts_service import TTSProviderError, get_tts_service

classroom_router = APIRouter()
router = APIRouter()


def get_quiz_service(db: Annotated[AsyncSession, Depends(get_db)]) -> QuizService:
    """Build the per-request service (shares the request's DB session)."""
    return QuizService(db)


Service = Annotated[QuizService, Depends(get_quiz_service)]

#: Teacher and student views are told apart by the ``view`` field.
QuizView = Annotated[QuizRead | QuizStudentRead, Field(discriminator="view")]

_NOT_FOUND = {404: {"model": Message, "description": "Not found, or you may not access it"}}
_FORBIDDEN = {403: {"model": Message, "description": "Not allowed, or classroom is archived"}}


# ====================================================================== #
# /classrooms/{classroom_id}/quizzes
# ====================================================================== #
@classroom_router.post(
    "",
    response_model=QuizRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a quiz with questions and options (classroom teachers)",
    responses={**_NOT_FOUND, **_FORBIDDEN},
)
@limiter.limit("30/minute")
async def create_quiz(
    request: Request,
    body: QuizCreate,
    access: ClassroomTeacherAccess,
    service: Service,
) -> QuizRead:
    """With ``published=true`` a to-do item is created for every student."""
    quiz = await service.create(access.classroom, body)
    return QuizRead.model_validate(quiz)


@classroom_router.get(
    "",
    response_model=Page[QuizSummary],
    summary="List quizzes (students see published only)",
    responses={**_NOT_FOUND},
)
async def list_quizzes(
    access: ClassroomMemberAccess,
    service: Service,
    published: Annotated[
        bool | None, Query(description="Teachers only: filter by published state")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[QuizSummary]:
    return await service.list_for_classroom(
        access.classroom.id,
        include_drafts=access.is_teacher,
        published=published,
        limit=limit,
        offset=offset,
        viewer_id=access.user.id,
    )


# ====================================================================== #
# /quizzes/{quiz_id}
# ====================================================================== #
@router.get(
    "/{quiz_id}",
    response_model=QuizView,
    summary="Get a quiz (students never receive the answer key)",
    responses={**_NOT_FOUND},
)
async def get_quiz(access: QuizMemberAccess, service: Service) -> QuizRead | QuizStudentRead:
    """Teachers get ``view: "teacher"`` with ``is_correct`` on options. Students get
    ``view: "student"``; short-answer questions have no options at all."""
    quiz = await service.load_full(access.quiz.id)
    if access.is_teacher:
        return QuizRead.model_validate(quiz)
    return QuizStudentRead.model_validate(quiz)


@router.patch(
    "/{quiz_id}",
    response_model=QuizRead,
    summary="Update a quiz (classroom teachers)",
    responses={
        **_NOT_FOUND,
        **_FORBIDDEN,
        409: {"model": Message, "description": "Attempts exist: questions/publish state are locked"},
        422: {"model": Message, "description": "A published quiz needs at least one question"},
    },
)
async def update_quiz(
    body: QuizUpdate, access: QuizTeacherAccess, service: Service
) -> QuizRead:
    """Sending ``questions`` replaces all of them (only while nobody has started the quiz)."""
    quiz = await service.update(access, body)
    return QuizRead.model_validate(quiz)


@router.delete(
    "/{quiz_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a quiz with all attempts (classroom teachers)",
    responses={**_NOT_FOUND, **_FORBIDDEN},
)
async def delete_quiz(access: QuizTeacherAccess, service: Service) -> Response:
    await service.delete(access)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{quiz_id}/start",
    response_model=AttemptStart,
    status_code=status.HTTP_201_CREATED,
    summary="Start (or resume) an attempt (students)",
    responses={
        200: {"model": AttemptStart, "description": "An open attempt was resumed"},
        **_NOT_FOUND,
        **_FORBIDDEN,
        409: {"model": Message, "description": "Already completed and retakes are not allowed"},
    },
)
@limiter.limit("30/minute")
async def start_quiz(
    request: Request,
    response: Response,
    access: QuizMemberAccess,
    service: Service,
) -> AttemptStart:
    """Returns the quiz WITHOUT the answer key and ``expires_at`` for timed quizzes.
    **201** for a new attempt, **200** when the open attempt is resumed."""
    started, created = await service.start(access)
    if not created:
        response.status_code = status.HTTP_200_OK
    return started


@router.post(
    "/{quiz_id}/submit",
    response_model=AttemptResult,
    summary="Submit the open attempt (students)",
    responses={
        **_NOT_FOUND,
        **_FORBIDDEN,
        409: {"model": Message, "description": "No open attempt, or the time limit has passed"},
        422: {"model": Message, "description": "An answer does not fit its question"},
    },
)
@limiter.limit("30/minute")
async def submit_quiz(
    request: Request,
    body: AttemptSubmit,
    access: QuizMemberAccess,
    service: Service,
) -> AttemptResult:
    """Auto-grades MCQ, true/false and short answers that have accepted answers. Unanswered
    questions simply score 0. Per-question results are returned, but never the answer key."""
    return await service.submit(access, body)


@router.get(
    "/{quiz_id}/my-attempt",
    response_model=MyAttemptRead,
    summary="Your latest attempt (students)",
    responses={**_NOT_FOUND, **_FORBIDDEN},
)
async def my_attempt(access: QuizMemberAccess, service: Service) -> MyAttemptRead:
    """``attempt`` is null before the first start. ``can_start`` tells the UI whether to show
    Start / Resume / Retake."""
    return await service.my_attempt(access)


@router.get(
    "/{quiz_id}/results",
    response_model=QuizResults,
    summary="All attempts and scores (classroom teachers)",
    responses={**_NOT_FOUND, **_FORBIDDEN},
)
async def quiz_results(
    access: QuizTeacherAccess,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> QuizResults:
    return await service.results(access, limit=limit, offset=offset)


@router.patch(
    "/{quiz_id}/attempts/{attempt_id}/answers/{question_id}",
    response_model=AttemptResult,
    summary="Grade one answer manually (classroom teachers)",
    responses={
        **_NOT_FOUND,
        **_FORBIDDEN,
        409: {"model": Message, "description": "Attempt not submitted yet"},
        422: {"model": Message, "description": "More points than the question is worth"},
    },
)
async def grade_answer_manually(
    attempt_id: uuid.UUID,
    question_id: uuid.UUID,
    body: GradeAnswer,
    access: QuizTeacherAccess,
    service: Service,
) -> AttemptResult:
    """For short-answer questions without accepted answers (or to override any answer).
    The attempt's total score is recomputed."""
    return await service.regrade_answer(access, attempt_id, question_id, body)

# ====================================================================== #
# LLM quiz generation (POST /quizzes/generate, /quizzes/generate-and-speak)
# ====================================================================== #
GENERATE_RATE_LIMIT = "3/minute"


def _user_key(request: Request) -> str:
    """Rate-limit per signed-in user (token hash); fall back to the client IP."""
    import hashlib

    from slowapi.util import get_remote_address

    auth = request.headers.get("authorization", "")
    return "user:" + hashlib.sha256(auth.encode()).hexdigest()[:24] if auth else get_remote_address(request)


async def _generate(
    body: QuizGenerateRequest, user: CurrentUser, db: AsyncSession, redis: Any, llm: LLMRouter  # noqa: ANN401
) -> tuple[Any, list[Any]]:
    user_id = user.id
    file = await require_file_access(db, user, body.file_id)
    classroom_id = await quiz_generate_service.resolve_classroom_id(db, user, file, body.classroom_id)
    await resolve_classroom_access(db, classroom_id, user)  # 404 early for non-members
    if body.chapter is not None:
        text = await get_chapter_text(db, body.file_id, body.chapter)
        title = f"{file.original_name} - chapter {body.chapter}"
    else:
        text = await get_or_extract_text(db, body.file_id)
        title = file.original_name
    questions = await quiz_generate_service.generate_questions(
        llm, redis, user_id, title, text, body.num_questions, body.difficulty, body.language
    )
    quiz = await quiz_generate_service.create_quiz_from_questions(
        db, user, file, classroom_id, f"Quiz: {title}", questions
    )
    return quiz, questions


@router.post(
    "/generate",
    response_model=QuizGenerateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a quiz from a document with AI",
    responses={
        **_NOT_FOUND,
        403: {"model": Message},
        422: {"model": Message, "description": "extraction unavailable / invalid quiz JSON"},
        429: {"model": Message},
        503: {"model": Message},
    },
)
@limiter.limit(GENERATE_RATE_LIMIT, key_func=_user_key)
async def generate_quiz(
    request: Request,
    body: QuizGenerateRequest,
    user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Any, Depends(get_redis)],
    llm: Annotated[LLMRouter, Depends(get_llm_router)],
) -> QuizGenerateResponse:
    """Teachers get a draft quiz in the classroom; students a private practice quiz."""
    quiz, questions = await _generate(body, user, db, redis, llm)
    return QuizGenerateResponse(
        quiz_id=quiz.id,
        classroom_id=quiz.classroom_id,
        is_practice=quiz.is_practice,
        questions=[GeneratedQuestionRead(**vars_of(q)) for q in questions],
    )


def vars_of(q: Any) -> dict[str, Any]:  # noqa: ANN401
    return {
        "question": q.question,
        "options": q.options,
        "correct_index": q.correct_index,
        "explanation": q.explanation,
    }


@router.post(
    "/generate-and-speak",
    summary="Generate a quiz and hear its first question (MP3)",
    response_class=Response,
    responses={200: {"content": {"audio/mpeg": {}}}, 403: {}, 404: {}, 422: {}, 429: {}, 503: {}},
)
@limiter.limit(GENERATE_RATE_LIMIT, key_func=_user_key)
async def generate_quiz_and_speak(
    request: Request,
    body: QuizGenerateRequest,
    user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Any, Depends(get_redis)],
    llm: Annotated[LLMRouter, Depends(get_llm_router)],
) -> Response:
    """Headers: ``X-Quiz-Id``, ``X-TTS-Engine: piper``, ``X-TTS-Voice``."""
    quiz, questions = await _generate(body, user, db, redis, llm)
    svc = get_tts_service()
    try:
        mp3 = await svc.synthesize(quiz_generate_service.spoken_first_question(questions[0]))
    except TTSProviderError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Text-to-speech is currently unavailable."
        ) from exc
    voice = svc.providers[0].default_voice() if svc.providers else ""
    return Response(
        content=mp3,
        media_type="audio/mpeg",
        headers={"X-Quiz-Id": str(quiz.id), "X-Classroom-Id": str(quiz.classroom_id), "X-TTS-Engine": "piper", "X-TTS-Voice": voice},
    )
