"""enable pgvector extension (vector search for handwritten notes and voice Q&A)

Revision ID: e5a1c3f7b210
Revises: d4b8f2c71a09
Create Date: 2026-12-15 00:00:00

Only turns the extension on. The tables that store vectors come in the next
migration, once the indexing step is built.

Requires the Postgres image built from docker/postgres/Dockerfile (pgvector
installed). On the old plain postgres:16-alpine image this migration fails
with 'extension "vector" is not available'.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "e5a1c3f7b210"
down_revision: Union[str, None] = "d4b8f2c71a09"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS vector")
