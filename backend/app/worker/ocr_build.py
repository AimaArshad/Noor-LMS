"""Audiobook build for handwritten notes, photos and scanned PDFs (OCR path).

Called by ``audiobook.build`` when the upload is an image, a ZIP of images, or
a PDF with no selectable text.

Streaming design (latency first)
--------------------------------
The pages are handled one at a time, in reading order:

    page 1: model streams paragraph 1 -> speak it -> paragraph 2 -> speak it ... -> page 2 ...

The vision model's reply is streamed, and each finished paragraph (or whole
code block) is turned into segments and spoken while the model is still
writing the rest of the page. So listening starts after the first paragraph,
not after the whole page. The player waits for segments that are not ready yet.

Each page's OCR result is stored in ``document_pages`` for teacher review and
for the search index (voice Q&A).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from typing import Any

from celery.utils.log import get_task_logger

task_logger = get_task_logger("educonnect.ocr_build")

OCR_UNAVAILABLE = (
    "The AI model that reads handwriting is not available. "
    "Check that the ollama service is running and the model is downloaded, then press Rebuild."
)


def _page_stream(ocr: Any, image: bytes, page_number: int) -> Iterator[Any]:
    """Chunks then the final ``OcrPage``; providers without streaming give one chunk."""
    stream = getattr(ocr, "stream_page", None)
    if stream is not None:
        yield from stream(image, page_number)
        return
    page = ocr.read_page(image, page_number)
    if page.markdown:
        yield page.markdown
    yield page


def build_ocr_audiobook(db: Any, ab: Any, file_bytes: bytes, mime: str) -> None:
    """Read every page with OCR and synthesise it immediately. Commits as it goes."""
    from app.ai.ocr import OcrPage, get_ocr_provider
    from app.ai.ollama_client import OllamaError, describe_timings
    from app.ai.page_images import PageImageError, count_pages, iter_page_images
    from app.core.config import settings
    from app.models.audiobook import AudiobookSection, AudiobookSegment
    from app.models.audiobook_enums import AudiobookStatus, SegmentStatus
    from app.models.document_page import DocumentPage
    from app.models.document_chunk import DocumentChunk
    from app.services.indexing import index_page
    from app.services.ocr_pages import ocr_page_to_book_parts, page_label_for
    from app.services.segmenter import build_segments
    from app.services.structure_extraction import ExtractedBook
    from app.services.tts_service import TTSProviderError, TTSService, build_providers
    from app.worker.audiobook_tasks import (
        _audio_key,
        _ffprobe_duration_ms,
        _segment_audio_path,
        _synthesise_segment,
        _touch,
    )

    ab_id: uuid.UUID = ab.id

    # Fresh start (idempotent rebuild)
    for model in (AudiobookSegment, AudiobookSection, DocumentPage, DocumentChunk):
        db.query(model).filter(model.audiobook_id == ab_id).delete(synchronize_session=False)
    db.commit()

    try:
        total_pages = min(count_pages(file_bytes, mime), settings.OCR_MAX_PAGES)
    except Exception as exc:  # noqa: BLE001
        ab.status = AudiobookStatus.FAILED
        ab.error = f"Could not open the pages of this file: {exc}"[:500]
        db.commit()
        return
    if total_pages == 0:
        ab.status = AudiobookStatus.FAILED
        ab.error = "No pages found in this file"
        db.commit()
        return

    ab.page_count = total_pages
    ab.pages_approximate = False
    db.commit()

    ocr = get_ocr_provider()
    tts = TTSService(providers=build_providers())
    voice = ab.voice or settings.PIPER_DEFAULT_VOICE

    next_seq = 0
    section_rows: list[Any] = []          # AudiobookSection rows in order
    current_section: Any | None = None    # section that text without a heading belongs to

    book_started = time.monotonic()
    topic = ""  # chapter/topic carried from page to page for the search index
    first_audio_logged = False

    def add_chunk(part: OcrPage, page_index: int) -> None:
        """Turn one piece of a page into sections + segments and speak it now."""
        nonlocal next_seq, current_section, first_audio_logged
        page, new_sections = ocr_page_to_book_parts(part, page_index)
        if not page.text and not new_sections:
            return
        drafts = build_segments(ExtractedBook(pages=[page], sections=new_sections, status="ok"))

        local_to_row: dict[int, Any] = {}
        for local_idx, sec in enumerate(new_sections):
            parent_id = None
            for prev in reversed(section_rows):
                if prev.level < sec.level:
                    parent_id = prev.id
                    break
            # The previous section of the same or a higher level ends before this one
            for prev in reversed(section_rows):
                if prev.end_page is None and prev.level >= sec.level:
                    prev.end_page = page_index if prev.start_page == page_index else page_index - 1
            row = AudiobookSection(
                id=uuid.uuid4(), audiobook_id=ab_id, seq=len(section_rows), parent_id=parent_id,
                level=sec.level, number=sec.number, title=sec.title, title_norm=sec.title.lower(),
                start_page=page_index, end_page=None,
            )
            db.add(row)
            section_rows.append(row)
            local_to_row[local_idx] = row

        new_segments: list[Any] = []
        for d in drafts:
            sec_row = local_to_row.get(d.section_index) if d.section_index is not None else None
            sec_row = sec_row or current_section
            if d.section_index is not None and d.section_index in local_to_row:
                current_section = local_to_row[d.section_index]
            seg = AudiobookSegment(
                audiobook_id=ab_id, seq=next_seq,
                section_id=sec_row.id if sec_row is not None else None,
                page_index=page_index, page_label=page.label,
                text=d.text, char_count=d.char_count, status=SegmentStatus.PENDING,
            )
            if sec_row is not None:
                if sec_row.first_segment_seq is None:
                    sec_row.first_segment_seq = next_seq
                sec_row.last_segment_seq = next_seq
            db.add(seg)
            new_segments.append(seg)
            next_seq += 1
        if local_to_row:
            current_section = section_rows[-1]

        # The book is listenable from the first chunk on.
        ab.status = AudiobookStatus.SYNTHESIZING
        db.commit()

        for seg in new_segments:
            try:
                mp3 = _synthesise_segment(tts, seg.text, voice)
            except TTSProviderError:
                task_logger.exception("TTS error on segment %d of %s", seg.seq, ab_id)
                seg.status = SegmentStatus.FAILED
                db.commit()
                continue
            dest = _segment_audio_path(ab_id, seg.seq)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(mp3)
            seg.audio_key = _audio_key(ab_id, seg.seq)
            seg.duration_ms = _ffprobe_duration_ms(dest, len(seg.text))
            seg.status = SegmentStatus.READY
            db.commit()
            if not first_audio_logged:
                first_audio_logged = True
                task_logger.info(
                    "First audio of %s ready after %.1fs", ab_id, time.monotonic() - book_started
                )

    try:
        pages = iter_page_images(file_bytes, mime)
        for page_index, image in enumerate(pages):
            _touch(db, ab_id)

            # 1. Read the page; speak each paragraph as soon as it is read
            started = time.monotonic()
            ocr_page: OcrPage | None = None
            chunks = 0
            try:
                for item in _page_stream(ocr, image, page_index + 1):
                    if isinstance(item, OcrPage):
                        ocr_page = item
                    else:
                        chunks += 1
                        add_chunk(OcrPage(page_index=page_index + 1, markdown=item), page_index)
                        _touch(db, ab_id)
            except OllamaError as exc:
                task_logger.error("OCR failed on page %d of %s: %s", page_index + 1, ab_id, exc)
                db.rollback()
                ab.status = AudiobookStatus.FAILED
                ab.error = OCR_UNAVAILABLE if page_index == 0 and chunks == 0 else (
                    f"Reading stopped at page {page_index + 1}: {exc}"[:500]
                )
                db.commit()
                return
            assert ocr_page is not None
            seconds = round(time.monotonic() - started, 1)
            task_logger.info(
                "OCR page %d/%d of %s took %.1fs (%s)", page_index + 1, total_pages, ab_id, seconds,
                describe_timings(ocr_page.timings) if ocr_page.timings else "no model timings",
            )

            # 2. End of page: hard-to-read warning and picture description
            add_chunk(OcrPage(
                page_index=page_index + 1, markdown="",
                page_description=ocr_page.page_description, legibility=ocr_page.legibility,
            ), page_index)

            # 3. Printed page number is only known at the end: relabel this page
            label = page_label_for(ocr_page)
            db.query(AudiobookSegment).filter(
                AudiobookSegment.audiobook_id == ab_id, AudiobookSegment.page_index == page_index
            ).update({AudiobookSegment.page_label: label}, synchronize_session=False)
            db.add(DocumentPage(
                audiobook_id=ab_id,
                page_index=page_index,
                page_label=label,
                printed_page_number=ocr_page.printed_page_number,
                source="ocr",
                markdown=ocr_page.markdown,
                page_description=ocr_page.page_description,
                legibility=ocr_page.legibility,
                ocr_seconds=seconds,
            ))
            db.commit()

            # 4. Voice Q&A index for this page (questions work while later pages are read)
            try:
                topic = index_page(
                    db, ab, page_index=page_index, page_label=label, markdown=ocr_page.markdown,
                    page_description=ocr_page.page_description, section_title=topic,
                )
            except Exception:  # noqa: BLE001 - search must never fail the audiobook
                db.rollback()
                task_logger.exception("Indexing failed for page %d of %s", page_index + 1, ab_id)
    except PageImageError as exc:
        ab.status = AudiobookStatus.FAILED
        ab.error = str(exc)[:500]
        db.commit()
        return

    # 5. Finish
    ready = (
        db.query(AudiobookSegment)
        .filter(AudiobookSegment.audiobook_id == ab_id, AudiobookSegment.status == SegmentStatus.READY)
        .all()
    )
    if not ready:
        ab.status = AudiobookStatus.FAILED
        ab.error = "No readable text was found on these pages"
        db.commit()
        return
    ab.total_duration_ms = sum(s.duration_ms or 0 for s in ready)
    ab.status = AudiobookStatus.READY
    ab.error = None
    db.commit()
    task_logger.info("OCR audiobook %s READY: %d pages, %d segments", ab_id, total_pages, len(ready))
