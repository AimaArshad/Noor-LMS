"""document_chunks: voice Q&A search index (passages + pgvector embeddings)

Revision ID: a7c4e9d2b318
Revises: f6b2d8e4c931
Create Date: 2026-12-16 10:20:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.document_chunk import EMBEDDING_DIM, Vector

revision: str = "a7c4e9d2b318"
down_revision: Union[str, None] = "f6b2d8e4c931"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "document_chunks",
        sa.Column("audiobook_id", sa.UUID(), nullable=False),
        sa.Column("classroom_id", sa.UUID(), nullable=False),
        sa.Column("page_index", sa.Integer(), nullable=False),
        sa.Column("page_label", sa.String(length=32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("section_title", sa.String(length=300), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["audiobook_id"], ["audiobooks.id"],
            name=op.f("fk_document_chunks_audiobook_id_audiobooks"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["classroom_id"], ["classrooms.id"],
            name=op.f("fk_document_chunks_classroom_id_classrooms"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_chunks")),
    )
    op.create_index("ix_document_chunks_audiobook_page", "document_chunks", ["audiobook_id", "page_index"])
    op.create_index(op.f("ix_document_chunks_classroom_id"), "document_chunks", ["classroom_id"])
    op.execute(
        "CREATE INDEX ix_document_chunks_embedding_hnsw ON document_chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute(
        "CREATE INDEX ix_document_chunks_text_fts ON document_chunks "
        "USING gin (to_tsvector('simple', text))"
    )


def downgrade() -> None:
    op.drop_table("document_chunks")
