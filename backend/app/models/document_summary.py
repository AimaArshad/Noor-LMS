"""Cached AI summaries of an uploaded file (whole document or one audiobook chapter)."""

from __future__ import annotations

import uuid

from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models._helpers import uuid_fk


class DocumentSummary(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One summary per (file, scope, mode).

    * ``scope``  — ``"document"`` or ``"section:<audiobook_section_id>"``
    * ``mode``   — ``brief`` | ``detailed`` | ``exam``
    * ``status`` — ``pending`` | ``ready`` | ``failed``
    """

    __tablename__ = "document_summaries"
    __table_args__ = (
        UniqueConstraint("file_id", "scope", "mode", name="uq_document_summaries_file_scope_mode"),
    )

    # Leading column of the unique constraint, so no separate index.
    file_id: Mapped[uuid.UUID] = uuid_fk("files.id", ondelete="CASCADE", index=False)
    scope: Mapped[str] = mapped_column(String(80), nullable=False, server_default="document")
    mode: Mapped[str] = mapped_column(String(16), nullable=False, server_default="brief")
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
