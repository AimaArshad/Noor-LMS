"""Pydantic schemas for voice command and transcription endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field


class VoiceCommandRequest(BaseModel):
    """Body for POST /voice/command."""

    text: str = Field(min_length=1, max_length=2000)
    audiobook_id: uuid.UUID | None = None
    #: Document the student is studying (questions are answered from it).
    file_id: uuid.UUID | None = None
    #: Accepted so Urdu can be wired later; replies are English for now.
    language: str = Field(default="en", max_length=8)

    model_config = {"extra": "forbid"}


class VoiceTarget(BaseModel):
    """Resolved navigation target."""

    audiobook_id: uuid.UUID | None = None
    section_seq: int | None = None
    segment_seq: int | None = None
    page: int | None = None
    file_id: uuid.UUID | None = None
    #: For "summarize": "document", "chapter" (section_seq set) or "current".
    scope: str | None = None


class VoiceSource(BaseModel):
    """A document passage an answer was based on."""

    file_id: uuid.UUID
    file_name: str
    chunk_index: int
    snippet: str


class VoiceCommandResponse(BaseModel):
    """Response from POST /voice/command."""

    intent: str
    action: str
    target: VoiceTarget
    speech: str
    #: Full text reply (answers to spoken questions).
    reply_text: str | None = None
    #: "brief" | "detailed" | "exam" for the summarize action.
    mode: str | None = None
    grounded: bool | None = None
    sources: list[VoiceSource] = Field(default_factory=list)
    #: What the client should do with the action (file_id, chapter, question, ...).
    params: dict[str, Any] = Field(default_factory=dict)
    #: Reserved for spoken replies from the server (always null for now).
    audio_url: str | None = None
    #: "en" or "ur" (anything else becomes "en"); replies are English for now.
    language: str = "en"
    #: For intent "ask": the question to send to POST /audiobooks/{id}/ask.
    question: str | None = None


class TranscribeResponse(BaseModel):
    """Response from POST /voice/transcribe."""

    text: str
    language: str = "en"

