"""merge study-assistant and OCR/voice-Q&A migration branches

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3, a7c4e9d2b318
Create Date: 2026-12-29 13:30:00

The study assistant keeps its per-file RAG chunks in ``file_chunks``; the OCR
branch's per-page voice Q&A index stays in ``document_chunks``. No schema change.
"""
from typing import Sequence, Union

revision: str = "b9c0d1e2f3a4"
down_revision: Union[str, Sequence[str], None] = ("a8b9c0d1e2f3", "a7c4e9d2b318")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
