"""Per-page text of an audiobook's source document, as read by OCR.

One row per page of a handwritten/scanned upload. It keeps what the vision
model returned (Markdown, picture description, legibility) so that:

* teachers can review and correct unclear pages,
* the search index (voice Q&A) can use the exact page text and descriptions,
* a rebuild can reuse earlier OCR instead of reading the pages again.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models._helpers import uuid_fk


class DocumentPage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_pages"
    __table_args__ = (
        # Also serves as the index for "all pages of this audiobook" lookups.
        UniqueConstraint("audiobook_id", "page_index", name="uq_document_pages_audiobook_page"),
    )

    audiobook_id: Mapped[uuid.UUID] = uuid_fk("audiobooks.id", ondelete="CASCADE", index=False)
    #: 0-based position in the upload.
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Label used everywhere else (printed page number if the page shows one).
    page_label: Mapped[str] = mapped_column(String(32), nullable=False)
    printed_page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: "ocr" today; "text" later for born-digital pages.
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="ocr")
    markdown: Mapped[str] = mapped_column(Text, nullable=False, default="")
    page_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: clear | partly_unclear | unreadable
    legibility: Mapped[str] = mapped_column(String(16), nullable=False, default="clear")
    #: Seconds the model took for this page (for tuning speed).
    ocr_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
