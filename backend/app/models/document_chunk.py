"""Text chunks for RAG over an extracted file."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.db.base import Base, UUIDPrimaryKeyMixin
from app.models._helpers import uuid_fk


class Vector768(UserDefinedType):
    """Inline pgvector type to avoid adding the pgvector Python dependency."""

    cache_ok = True

    def get_col_spec(self, **_kw: object) -> str:
        return "vector(768)"


class DocumentChunk(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint(
            "file_id",
            "chunk_index",
            name="uq_document_chunks_file_id_chunk_index",
        ),
    )

    file_id: Mapped[uuid.UUID] = uuid_fk("files.id", ondelete="CASCADE")
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Deferred: never loaded/written unless used, so databases without pgvector
    # (where migration 0005 skips this column) keep working with keyword search.
    embedding = mapped_column(Vector768(), nullable=True, deferred=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
