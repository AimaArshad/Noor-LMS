"""Voice command and transcription endpoints.

POST /voice/command   — parse a text command and resolve DB targets
POST /voice/transcribe — transcribe uploaded audio via faster-whisper
"""

import asyncio
import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import CurrentUser
from app.core.rate_limit import limiter
from app.core.redis import get_redis
from app.db.session import get_db
from app.services.llm_service import LLMRouter, get_llm_router
from app.schemas.voice import TranscribeResponse, VoiceCommandRequest, VoiceCommandResponse
from app.services.transcription_service import transcribe_audio as _do_transcribe
from app.services.voice_command_service import resolve_voice_command

router = APIRouter()

_MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB


def _get_db_dep(db: Annotated[AsyncSession, Depends(get_db)]) -> AsyncSession:
    return db


# ---------------------------------------------------------------------------
# POST /voice/command
# ---------------------------------------------------------------------------


@router.post(
    "/command",
    response_model=VoiceCommandResponse,
    summary="Resolve a voice command to a navigation action",
    responses={401: {}, 404: {}},
)
async def voice_command(
    body: VoiceCommandRequest,
    user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Any, Depends(get_redis)],
    llm: Annotated[LLMRouter, Depends(get_llm_router)],
) -> VoiceCommandResponse:
    """Parse *text* (a voice transcript) and resolve it against the caller's
    accessible audiobooks.

    * ``audiobook_id`` pins the target book; omit to let the service pick the
      best match from the caller's library.
    * Response ``speech`` is the sentence to read aloud (screen-reader / TTS).
    * Response ``action`` is the UI action to perform on the client.
    * Study: "summarize ..." returns ``action=summarize``; a spoken question
      ("what is ...", "explain ...") returns ``action=answer`` with the answer
      in ``speech`` / ``reply_text`` (from ``file_id`` / the open book).
    """
    return await resolve_voice_command(
        text=body.text,
        db=db,
        user=user,
        audiobook_id=body.audiobook_id,
        file_id=body.file_id,
        language=body.language,
        redis=redis,
        llm=llm,
    )


# ---------------------------------------------------------------------------
# POST /voice/transcribe
# ---------------------------------------------------------------------------


@router.post(
    "/transcribe",
    response_model=TranscribeResponse,
    summary="Transcribe audio to text (faster-whisper base.en)",
    responses={401: {}, 413: {}, 503: {}},
)
@limiter.limit("10/minute")
async def transcribe_audio(
    request: Request,
    user: CurrentUser,
    audio: Annotated[UploadFile, File(description="Audio file (WAV, WebM, MP3, OGG — max 10 MB)")],
) -> TranscribeResponse:
    """Accept an audio upload and return the English transcript.

    * Model: ``faster-whisper`` ``base.en``, CPU, int8.
    * Model is lazy-loaded on first call; subsequent calls are fast.
    * Max file size: 10 MB.
    """
    data = await audio.read(_MAX_AUDIO_BYTES + 1)
    if len(data) > _MAX_AUDIO_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            "Audio file exceeds the 10 MB limit",
        )
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Audio file is empty")

    # Tell the decoder the real container (browsers record WebM/Ogg, not WAV).
    suffix = os.path.splitext(audio.filename or "")[1].lower()
    if suffix not in {".wav", ".webm", ".ogg", ".mp3", ".m4a", ".mp4"}:
        suffix = ".webm"
    try:
        text = await asyncio.to_thread(_do_transcribe, data, suffix)
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"Transcription failed: {exc}",
        ) from exc

    return TranscribeResponse(text=text, language="en")
