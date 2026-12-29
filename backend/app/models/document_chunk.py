"""Search index for voice Q&A: small passages of an audiobook's source, with embeddings.

Each page is cut into passages that never cross a page, so every answer can
cite its page. A program is always one passage, and a picture description is
its own passage, so "what does the code on page 4 do?" and "who is in the
comic on page 7?" find exactly the right thing.

Search is hybrid (see ``app.services.indexing``):
* ``embedding``: meaning (multilingual-e5-small, 384 numbers, cosine distance)
* ``to_tsvector('simple', text)``: exact words, names and code identifiers
"""

from __future__ import annotations

import uuid

from sqlalchemy import Index, Integer, String, Text
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models._helpers import uuid_fk

EMBEDDING_DIM = 384


class Vector(UserDefinedType):
    """pgvector column without an extra Python package: values travel as '[0.1,0.2,...]'."""

    cache_ok = True

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def get_col_spec(self, **_: object) -> str:
        return f"vector({self.dim})"

    def bind_processor(self, dialect):
        def process(value):
            if value is None:
                return None
            return "[" + ",".join(f"{float(x):.7g}" for x in value) + "]"
        return process

    def result_processor(self, dialect, coltype):
        def process(value):
            if value is None or isinstance(value, list):
                return value
            return [float(x) for x in str(value).strip("[]").split(",") if x]
        return process


class DocumentChunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        Index("ix_document_chunks_audiobook_page", "audiobook_id", "page_index"),
        Index(
            "ix_document_chunks_embedding_hnsw", "embedding",
            postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_document_chunks_text_fts", sa_text("to_tsvector('simple', text)"),
            postgresql_using="gin",
        ),
    )

    audiobook_id: Mapped[uuid.UUID] = uuid_fk("audiobooks.id", ondelete="CASCADE", index=False)
    #: Kept for class-wide search later ("which notes in my class mention X?").
    classroom_id: Mapped[uuid.UUID] = uuid_fk("classrooms.id", ondelete="CASCADE")
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_label: Mapped[str] = mapped_column(String(32), nullable=False)
    #: Order of the passage on its page (0, 1, 2 ...).
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: text | code | picture
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    #: Programming language for code passages ("python"), else "".
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    #: Chapter/topic the passage is under, if known.
    section_title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
