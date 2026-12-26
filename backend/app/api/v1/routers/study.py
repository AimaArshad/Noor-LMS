"""Study assistant endpoints (NotebookLM-style summaries and Q&A).

GET  /study/classrooms/{classroom_id}/sources   readable documents of a class
POST /study/files/{file_id}/summary             create / fetch a cached summary
GET  /study/files/{file_id}/summary             poll a summary
POST /study/ask                                 ask a question (documents, else general knowledge)

Errors: 422 "extraction unavailable", 429 daily AI budget, 503 no AI provider.
"""

# NOTE: no `from __future__ import annotations`: slowapi's wrapper breaks FastAPI's
# resolution of string annotations (same as the accessibility router).

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.classroom_deps import resolve_classroom_access
from app.core.config import settings
from app.core.deps import CurrentUser
from app.core.file_access import require_file_access
from app.core.rate_limit import limiter
from app.core.redis import get_redis
from app.db.session import AsyncSessionLocal, get_db
from app.models import File
from app.schemas.common import Message
from app.schemas.study import (
    AskRequest,
    AskResponse,
    StudySource,
    SummaryMode,
    SummaryRead,
    SummaryRequest,
)
from app.services import study_service, summary_service
from app.services.llm_service import LLMRouter, get_llm_router

router = APIRouter()

DB = Annotated[AsyncSession, Depends(get_db)]
Redis = Annotated[Any, Depends(get_redis)]
LLM = Annotated[LLMRouter, Depends(get_llm_router)]

_ERRORS = {
    403: {"model": Message},
    404: {"model": Message},
    422: {"model": Message, "description": "extraction unavailable"},
    429: {"model": Message, "description": "Daily AI limit reached"},
    503: {"model": Message, "description": "No AI provider available"},
}


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Session factory for background jobs (overridden in tests)."""
    return AsyncSessionLocal


@router.get(
    "/classrooms/{classroom_id}/sources",
    response_model=list[StudySource],
    summary="Readable documents of a classroom",
    responses={404: {"model": Message}},
)
async def list_sources(classroom_id: uuid.UUID, user: CurrentUser, db: DB) -> list[StudySource]:
    access = await resolve_classroom_access(db, classroom_id, user)
    return await study_service.classroom_sources(db, classroom_id, access.role)


@router.post(
    "/files/{file_id}/summary",
    response_model=SummaryRead,
    summary="Summarize a document or one of its chapters",
    responses={202: {"model": SummaryRead, "description": "Being generated; poll GET"}, **_ERRORS},
)
@limiter.limit(settings.STUDY_RATE_LIMIT)
async def create_summary(
    request: Request,
    response: Response,
    file_id: uuid.UUID,
    body: SummaryRequest,
    user: CurrentUser,
    db: DB,
    redis: Redis,
    llm: LLM,
    background: BackgroundTasks,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> SummaryRead:
    """Returns the cached summary (200) or starts generating one (202, ``status=pending``)."""
    file = await require_file_access(db, user, file_id)
    row, start_job = await summary_service.request_summary(
        db, redis, llm, user, file, body.mode, body.section_id, refresh=body.refresh
    )
    if start_job:
        background.add_task(summary_service.run_summary_job, session_factory, redis, llm, user.id, row.id)
    if row.status == "pending":
        response.status_code = status.HTTP_202_ACCEPTED
    return SummaryRead.model_validate(row)


@router.get(
    "/files/{file_id}/summary",
    response_model=SummaryRead,
    summary="Get a summary (poll while pending)",
    responses={403: {"model": Message}, 404: {"model": Message}},
)
async def read_summary(
    file_id: uuid.UUID,
    user: CurrentUser,
    db: DB,
    mode: Annotated[SummaryMode, Query()] = "brief",
    section_id: Annotated[uuid.UUID | None, Query()] = None,
) -> SummaryRead:
    await require_file_access(db, user, file_id)
    row = await summary_service.get_summary(db, file_id, mode, section_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No summary yet")
    return SummaryRead.model_validate(row)


@router.post(
    "/ask",
    response_model=AskResponse,
    summary="Ask a question about class documents",
    responses=_ERRORS,
)
@limiter.limit(settings.STUDY_RATE_LIMIT)
async def ask(
    request: Request,
    body: AskRequest,
    user: CurrentUser,
    db: DB,
    redis: Redis,
    llm: LLM,
) -> AskResponse:
    """Answers from the selected documents (or all documents of ``classroom_id``).

    When the documents do not cover the question, the answer comes from general
    knowledge and starts with "This is outside the provided material."
    """
    files: list[File] = []
    seen: set[uuid.UUID] = set()
    for fid in body.file_ids:
        if fid not in seen:
            seen.add(fid)
            files.append(await require_file_access(db, user, fid))
    if body.classroom_id is not None and not body.file_ids:
        access = await resolve_classroom_access(db, body.classroom_id, user)
        for src in await study_service.classroom_sources(db, body.classroom_id, access.role):
            f = await db.get(File, src.file_id)
            if f is not None:
                files.append(f)
    return await study_service.answer_question(
        db,
        redis,
        llm,
        user,
        body.question.strip(),
        files,
        body.history,
        require_text=len(body.file_ids) == 1,
    )
