"""quiz generation columns

Revision ID: a8b9c0d1e2f3
Revises: f6a7b8c9d0e1
Create Date: 2026-12-28 00:00:00

Adds to ``quizzes`` (all nullable or with a server default):
* created_by_id  - user who generated the quiz (NULL for classic teacher quizzes)
* source_file_id - file the quiz was generated from
* is_practice    - private practice quiz of a student (default false)
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a8b9c0d1e2f3"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "quizzes",
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "quizzes",
        sa.Column("source_file_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "quizzes",
        sa.Column("is_practice", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_foreign_key(
        op.f("fk_quizzes_created_by_id_users"), "quizzes", "users", ["created_by_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        op.f("fk_quizzes_source_file_id_files"), "quizzes", "files", ["source_file_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(op.f("ix_quizzes_created_by_id"), "quizzes", ["created_by_id"])
    op.create_index(op.f("ix_quizzes_source_file_id"), "quizzes", ["source_file_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_quizzes_source_file_id"), table_name="quizzes")
    op.drop_index(op.f("ix_quizzes_created_by_id"), table_name="quizzes")
    op.drop_constraint(op.f("fk_quizzes_source_file_id_files"), "quizzes", type_="foreignkey")
    op.drop_constraint(op.f("fk_quizzes_created_by_id_users"), "quizzes", type_="foreignkey")
    op.drop_column("quizzes", "is_practice")
    op.drop_column("quizzes", "source_file_id")
    op.drop_column("quizzes", "created_by_id")
