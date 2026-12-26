"""Shared authorization for endpoints that take a ``file_id``.

Same rules as the file download (``FileService.can_access``: admin, uploader,
classroom member for material/assignment attachments, submitter / teacher for
submissions) plus the audiobook manifest rule (member of a classroom that has
an audiobook built from the file).
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Audiobook, ClassroomMember, File, User
from app.services.file_service import FileService
from app.services.storage import get_storage


async def require_file_access(db: AsyncSession, user: User, file_id: uuid.UUID) -> File:
    """Return the file, or raise 404 (missing) / 403 (not allowed)."""
    file = await db.get(File, file_id)
    if file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")

    if await FileService(db, get_storage("local")).can_access(file, user):
        return file

    via_audiobook = await db.scalar(
        select(Audiobook.id)
        .join(ClassroomMember, ClassroomMember.classroom_id == Audiobook.classroom_id)
        .where(Audiobook.file_id == file_id, ClassroomMember.user_id == user.id)
        .limit(1)
    )
    if via_audiobook is not None:
        return file

    raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have access to this file")
