# """Accessibility endpoints: TTS synthesis, voice listing.

# Access control: any authenticated user can use TTS.
# File-scoped TTS (read-aloud) will be added in a later step and will
# check ``FileService.can_access`` / classroom membership.
# """

# from __future__ import annotations

# import logging

# # from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
# from fastapi import APIRouter,  Depends, HTTPException, Query, Request, status
# from fastapi.responses import Response

# from app.core.deps import get_current_user
# from app.core.config import settings
# from app.core.rate_limit import limiter
# from app.models.user import User
# from app.schemas.accessibility import TTSRequest, VoiceRead
# from app.services.tts_service import TTSProviderError, get_tts_service
# from app.utils.sanitize import clean_multiline

# logger = logging.getLogger("educonnect.accessibility")

# router = APIRouter()


# @router.post(
#     "/tts",
#     summary="Synthesize text to speech (MP3)",
#     response_class=Response,
#     responses={
#         200: {"content": {"audio/mpeg": {}}, "description": "MP3 audio"},
#         422: {"description": "Empty or invalid text / voice"},
#         503: {"description": "No TTS provider available"},
#     },
# )
# @limiter.limit(settings.TTS_RATE_LIMIT)
# async def text_to_speech(
#     request: Request,
#     # body: TTSRequest = Body(...),  # <--- THIS IS THE FIX
#        body: TTSRequest, 
   
#     _user: User = Depends(get_current_user),
# ) -> Response:
#     """Return an MP3 audio stream of the given text.

#     Synthesis always uses natural speed (1.0).  Playback speed is
#     applied client-side by the ``<audio>`` element's ``playbackRate``.

#     Text is sanitised (control characters stripped) before synthesis.
#     An empty string after sanitisation is rejected with 422.
#     """
#     # Sanitise control characters using the project's existing sanitiser.
#     cleaned = clean_multiline(body.text).strip()
#     if not cleaned:
#         raise HTTPException(
#             status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
#             detail="text must not be empty after sanitisation",
#         )

#     svc = get_tts_service()
#     try:
#         mp3_bytes = await svc.synthesize(cleaned, voice=body.voice)
#     except TTSProviderError as exc:
#         logger.error("TTS synthesis failed: %s", exc)
#         raise HTTPException(
#             status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
#             detail="Text-to-speech is currently unavailable.",
#         ) from exc
#     return Response(content=mp3_bytes, media_type="audio/mpeg")


# @router.get("/voices", summary="List available TTS voices")
# async def list_voices(
#     language: str | None = Query(
#         None,
#         description="Filter by language code prefix (e.g. 'en', 'en_US').",
#     ),
#     _user: User = Depends(get_current_user),
# ) -> list[VoiceRead]:
#     """Return every voice the server can synthesize with.

#     Pass ``?language=en`` to filter to English voices (prefix match).
#     """
#     svc = get_tts_service()
#     voices = [
#         VoiceRead(id=v.id, name=v.name, language=v.language, provider=v.provider)
#         for v in svc.list_voices()
#     ]
#     if language is not None:
#         prefix = language.lower()
#         voices = [v for v in voices if v.language.lower().startswith(prefix)]
#     return voices





"""Accessibility endpoints: TTS synthesis, voice listing.

Access control: any authenticated user can use TTS.
File-scoped TTS (read-aloud) will be added in a later step and will
check ``FileService.can_access`` / classroom membership.
"""

# from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response

from app.core.deps import get_current_user
from app.core.config import settings
from app.core.rate_limit import limiter
from app.models.user import User
from app.schemas.accessibility import TTSRequest, VoiceRead
from app.services.tts_service import TTSProviderError, get_tts_service
from app.utils.sanitize import clean_multiline

logger = logging.getLogger("educonnect.accessibility")

router = APIRouter()


@router.post(
    "/tts",
    summary="Synthesize text to speech (MP3)",
    response_class=Response,
    responses={
        200: {"content": {"audio/mpeg": {}}, "description": "MP3 audio"},
        422: {"description": "Empty or invalid text / voice"},
        503: {"description": "No TTS provider available"},
    },
)
@limiter.limit(settings.TTS_RATE_LIMIT)
async def text_to_speech(
    request: Request,
    body: TTSRequest = Body(...),  # <--- MAKE SURE THIS IS UNCOMMENTED
    _user: User = Depends(get_current_user),
) -> Response:
    """Return an MP3 audio stream of the given text."""
    # Sanitise control characters using the project's existing sanitiser.
    cleaned = clean_multiline(body.text).strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="text must not be empty after sanitisation",
        )

    svc = get_tts_service()
    try:
        mp3_bytes = await svc.synthesize(cleaned, voice=body.voice)
    except TTSProviderError as exc:
        logger.error("TTS synthesis failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Text-to-speech is currently unavailable.",
        ) from exc
    return Response(content=mp3_bytes, media_type="audio/mpeg")


@router.get("/voices", summary="List available TTS voices")
async def list_voices(
    language: str | None = Query(
        None,
        description="Filter by language code prefix (e.g. 'en', 'en_US').",
    ),
    _user: User = Depends(get_current_user),
) -> list[VoiceRead]:
    """Return every voice the server can synthesize with."""
    svc = get_tts_service()
    voices = [
        VoiceRead(id=v.id, name=v.name, language=v.language, provider=v.provider)
        for v in svc.list_voices()
    ]
    if language is not None:
        prefix = language.lower()
        voices = [v for v in voices if v.language.lower().startswith(prefix)]
    return voices

# --------------------------------------------------------------------------- #
# Summarize (raw text, a document, or one chapter)
# --------------------------------------------------------------------------- #
import hashlib  # noqa: E402
from typing import Any  # noqa: E402

from slowapi.util import get_remote_address  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.deps import CurrentUser  # noqa: E402
from app.core.file_access import require_file_access  # noqa: E402
from app.core.redis import get_redis  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.schemas.accessibility import SummarizeRequest, SummarizeResponse  # noqa: E402
from app.services import summarize_service  # noqa: E402
from app.services.llm_service import LLMRouter, get_llm_router  # noqa: E402
from app.services.text_extraction_service import get_chapter_text, get_or_extract_text  # noqa: E402

SUMMARIZE_RATE_LIMIT = "5/minute"


def _user_key(request: Request) -> str:
    """Rate-limit per signed-in user (token hash); fall back to the client IP."""
    auth = request.headers.get("authorization", "")
    if auth:
        return "user:" + hashlib.sha256(auth.encode()).hexdigest()[:24]
    return get_remote_address(request)


@router.post(
    "/summarize",
    response_model=SummarizeResponse,
    summary="Summarize text, a document or one chapter",
    responses={
        403: {"description": "No access to the file"},
        404: {"description": "File or chapter not found"},
        422: {"description": "Invalid request, or extraction unavailable"},
        429: {"description": "Rate limit or daily AI budget reached"},
        503: {"description": "No AI provider available"},
    },
)
@limiter.limit(SUMMARIZE_RATE_LIMIT, key_func=_user_key)
async def summarize(
    request: Request,
    body: SummarizeRequest,
    user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    redis: Any = Depends(get_redis),
    llm: LLMRouter = Depends(get_llm_router),
) -> SummarizeResponse:
    """Short spoken-style summary for blind students (see ``summarize_service``)."""
    user_id = user.id
    if body.file_id is not None:
        await require_file_access(db, user, body.file_id)
        if body.chapter is not None:
            text = await get_chapter_text(db, body.file_id, body.chapter)
        else:
            text = await get_or_extract_text(db, body.file_id)
    else:
        text = body.text or ""
    result = await summarize_service.summarize(llm, redis, user_id, text, body.language, body.style)
    return SummarizeResponse(
        summary_text=result.summary_text, language=body.language, truncated=result.truncated
    )


# --------------------------------------------------------------------------- #
# Ask (grounded Q&A) and ask-and-speak (answer as Piper audio)
# --------------------------------------------------------------------------- #
from urllib.parse import quote  # noqa: E402

from app.core.classroom_deps import resolve_classroom_access  # noqa: E402
from app.models import File as FileModel  # noqa: E402
from app.schemas.accessibility import AccessibilityAskRequest  # noqa: E402
from app.schemas.study import AskResponse  # noqa: E402
from app.services import study_service  # noqa: E402

ASK_RATE_LIMIT = "10/minute"
ASK_SPEAK_RATE_LIMIT = "5/minute"


async def _answer(body: AccessibilityAskRequest, user: User, db: Any, redis: Any, llm: LLMRouter) -> AskResponse:  # noqa: ANN401
    files: list[FileModel] = []
    if body.file_id is not None:
        files.append(await require_file_access(db, user, body.file_id))
    elif body.classroom_id is not None:
        access = await resolve_classroom_access(db, body.classroom_id, user)
        for src in await study_service.classroom_sources(db, body.classroom_id, access.role):
            f = await db.get(FileModel, src.file_id)
            if f is not None:
                files.append(f)
    return await study_service.answer_question(
        db, redis, llm, user, body.question.strip(), files, None, require_text=body.file_id is not None
    )


@router.post(
    "/ask",
    response_model=AskResponse,
    summary="Ask a question about a document (text answer)",
    responses={403: {}, 404: {}, 422: {}, 429: {}, 503: {}},
)
@limiter.limit(ASK_RATE_LIMIT, key_func=_user_key)
async def ask(
    request: Request,
    body: AccessibilityAskRequest,
    user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    redis: Any = Depends(get_redis),
    llm: LLMRouter = Depends(get_llm_router),
) -> AskResponse:
    return await _answer(body, user, db, redis, llm)


@router.post(
    "/ask-and-speak",
    summary="Ask a question and get the answer as spoken audio (MP3)",
    response_class=Response,
    responses={200: {"content": {"audio/mpeg": {}}}, 403: {}, 404: {}, 422: {}, 429: {}, 503: {}},
)
@limiter.limit(ASK_SPEAK_RATE_LIMIT, key_func=_user_key)
async def ask_and_speak(
    request: Request,
    body: AccessibilityAskRequest,
    user: CurrentUser,
    db: AsyncSession = Depends(get_db),
    redis: Any = Depends(get_redis),
    llm: LLMRouter = Depends(get_llm_router),
) -> Response:
    """MP3 of the answer (Piper). Headers: ``X-TTS-Engine``, ``X-TTS-Voice``,
    ``X-Grounded`` and ``X-Answer-Text`` (URL-encoded, first 1500 characters)."""
    result = await _answer(body, user, db, redis, llm)
    svc = get_tts_service()
    try:
        mp3 = await svc.synthesize(result.answer)
    except TTSProviderError as exc:
        logger.error("TTS synthesis failed: %s", exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Text-to-speech is currently unavailable."
        ) from exc
    voice = svc.providers[0].default_voice() if svc.providers else ""
    return Response(
        content=mp3,
        media_type="audio/mpeg",
        headers={
            "X-TTS-Engine": "piper",
            "X-TTS-Voice": voice,
            "X-Grounded": str(result.grounded).lower(),
            "X-Answer-Text": quote(result.answer[:1500]),
        },
    )
