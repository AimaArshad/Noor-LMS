"""Schemas for the study assistant (AI summaries + spoken Q&A)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel

SummaryMode = Literal["brief", "detailed", "exam"]
SummaryStatus = Literal["pending", "ready", "failed"]


class SummaryRequest(BaseModel):
    """Body for POST /study/files/{file_id}/summary."""

    mode: SummaryMode = "brief"
    #: Summarize one audiobook chapter/topic instead of the whole document.
    section_id: uuid.UUID | None = None
    #: Regenerate even when a cached summary exists.
    refresh: bool = False

    model_config = {"extra": "forbid"}


class SummaryRead(ORMModel):
    id: uuid.UUID
    file_id: uuid.UUID
    scope: str
    mode: str
    status: SummaryStatus
    title: str | None = None
    content: str | None = None
    provider: str | None = None
    error: str | None = None
    updated_at: datetime


class HistoryTurn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=6000)


class AskRequest(BaseModel):
    """Body for POST /study/ask.

    Scope: ``file_ids`` (specific documents) or ``classroom_id`` (every
    readable document of that class). With neither, the answer comes from
    general knowledge and says so.
    """

    question: str = Field(min_length=1, max_length=2000)
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    classroom_id: uuid.UUID | None = None
    history: list[HistoryTurn] = Field(default_factory=list, max_length=6)
    #: Accepted for future Urdu support; answers are English for now.
    language: str = Field(default="en", max_length=8)

    model_config = {"extra": "forbid"}


class AnswerSource(BaseModel):
    file_id: uuid.UUID
    file_name: str
    chunk_index: int
    snippet: str


class AskResponse(BaseModel):
    answer: str
    #: True when the answer is based on the class documents.
    grounded: bool
    sources: list[AnswerSource] = Field(default_factory=list)
    provider: str | None = None


class StudySource(BaseModel):
    """A readable document of a classroom."""

    file_id: uuid.UUID
    name: str
    mime_type: str
    origin: Literal["material", "assignment", "audiobook"]
    title: str
    audiobook_id: uuid.UUID | None = None
