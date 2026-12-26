"""file extraction cache and document chunks

Revision ID: e5c1d2f3a4b6
Revises: d4b8f2c71a09
Create Date: 2026-11-21 00:00:00

New tables
----------
* file_extractions  - cached extracted text per file (PK: file_id)
* document_chunks   - ~800-char chunks for RAG (embedding vector(768) NULL)
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e5c1d2f3a4b6"
down_revision: Union[str, None] = "d4b8f2c71a09"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


class _Vector768(sa.types.UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **_kw: object) -> str:
        return "vector(768)"


def _vector_available() -> bool:
    """pgvector is optional: plain postgres images (e.g. postgres:16-alpine) lack it."""
    bind = op.get_bind()
    return bool(
        bind.execute(
            sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
        ).scalar()
    )


def upgrade() -> None:
    # The embedding column needs pgvector; without it chunks still work (keyword search).
    has_vector = _vector_available()
    if has_vector:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "file_extractions",
        sa.Column("file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.id"],
            name=op.f("fk_file_extractions_file_id_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("file_id", name=op.f("pk_file_extractions")),
    )

    op.create_table(
        "document_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        *([sa.Column("embedding", _Vector768(), nullable=True)] if has_vector else []),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.id"],
            name=op.f("fk_document_chunks_file_id_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_chunks")),
        sa.UniqueConstraint(
            "file_id",
            "chunk_index",
            name="uq_document_chunks_file_id_chunk_index",
        ),
    )
    op.create_index(op.f("ix_document_chunks_file_id"), "document_chunks", ["file_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_document_chunks_file_id"), table_name="document_chunks")
    op.drop_table("document_chunks")
    op.drop_table("file_extractions")
    # NOTE: do not drop the vector extension; other objects may depend on it.
