"""AI status endpoints.

GET  /ai/health  — is Ollama up, are the models pulled and loaded, is pgvector on?
POST /ai/warm-up — load the OCR/Q&A model into memory now (teacher/admin only)
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.ollama_client import AsyncOllamaClient, OllamaError
from app.core.config import settings
from app.core.deps import CurrentUser, require_role
from app.db.session import get_db
from app.models.enums import UserRole

router = APIRouter()


class AiHealth(BaseModel):
    ollama_reachable: bool
    ocr_model: str
    ocr_model_pulled: bool
    qa_model: str
    qa_model_pulled: bool
    loaded_models: list[str]
    pgvector_enabled: bool
    detail: str | None = None


def _has_model(pulled: list[str], name: str) -> bool:
    # "qwen3-vl:4b-instruct" matches exactly; a bare name matches its ":latest" tag.
    wanted = name if ":" in name else f"{name}:latest"
    return wanted in pulled


@router.get("/health", response_model=AiHealth, summary="Status of the local AI models")
async def ai_health(
    user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AiHealth:
    client = AsyncOllamaClient()
    pulled: list[str] = []
    loaded: list[str] = []
    reachable = True
    detail: str | None = None
    try:
        pulled = await client.list_models()
        loaded = await client.loaded_models()
    except OllamaError as exc:
        reachable = False
        detail = str(exc)

    result = await db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
    pgvector = result.scalar() is not None

    return AiHealth(
        ollama_reachable=reachable,
        ocr_model=settings.OCR_MODEL,
        ocr_model_pulled=_has_model(pulled, settings.OCR_MODEL),
        qa_model=settings.QA_MODEL,
        qa_model_pulled=_has_model(pulled, settings.QA_MODEL),
        loaded_models=loaded,
        pgvector_enabled=pgvector,
        detail=detail,
    )


@router.post(
    "/warm-up",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Load the AI model into memory",
    dependencies=[Depends(require_role(UserRole.TEACHER, UserRole.ADMIN))],
)
async def ai_warm_up() -> None:
    client = AsyncOllamaClient()
    try:
        for model in {settings.OCR_MODEL, settings.QA_MODEL}:
            await client.warm_up(model)
    except OllamaError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
