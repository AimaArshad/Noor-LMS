"""Build and search the voice Q&A index (``document_chunks``).

Indexing is incremental and fast:
* handwritten/scanned uploads: each page is indexed right after it is read,
  so questions work on page 1 while page 2 is still being read;
* typed PDFs/DOCX/TXT: the whole book is indexed right after text extraction,
  before the (slower) speech synthesis, so Q&A works from the start.

If the embedding model cannot be loaded, passages are still stored without
vectors, so word search keeps working and a later rebuild fills them in. An
indexing problem never fails the audiobook itself.

Search is hybrid: meaning (vector) + exact words (full text), merged with
reciprocal rank fusion, so both "how do I repeat something" and "range()"
find the right page.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text as sql_text

from app.services.chunking import ChunkDraft, chunk_page

logger = logging.getLogger(__name__)

RRF_K = 60
CANDIDATES = 30

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how", "i",
    "in", "is", "it", "me", "my", "of", "on", "or", "page", "pages", "tell", "that", "the", "this",
    "to", "was", "what", "when", "where", "which", "who", "why", "with", "you", "about", "please",
}


def embedding_text(chunk: ChunkDraft, document_title: str, page_label: str) -> str:
    """What the embedder sees: the passage plus where it is (title, topic, page)."""
    where = " / ".join(x for x in (document_title, chunk.section_title) if x)
    kind = {"code": "Code", "picture": "Picture description"}.get(chunk.kind, "Text")
    return f"{where} (page {page_label}). {kind}: {chunk.text}"


def _embed_or_none(texts: list[str]) -> list[list[float] | None]:
    from app.ai.embeddings import get_embedder

    if not texts:
        return []
    try:
        return list(get_embedder().embed_passages(texts))
    except Exception:
        logger.exception("Embedding failed; storing passages for word search only")
        return [None] * len(texts)


def index_page(
    db: Any,
    ab: Any,
    *,
    page_index: int,
    page_label: str,
    markdown: str,
    page_description: str = "",
    section_title: str = "",
) -> str:
    """(Re)index one page with a sync session. Returns the topic current at the page end."""
    from app.models.document_chunk import DocumentChunk

    started = time.monotonic()
    db.query(DocumentChunk).filter(
        DocumentChunk.audiobook_id == ab.id, DocumentChunk.page_index == page_index
    ).delete(synchronize_session=False)
    drafts, section_title = chunk_page(markdown, page_description, section_title)
    vectors = _embed_or_none([embedding_text(d, ab.title, page_label) for d in drafts])
    for pos, (d, vec) in enumerate(zip(drafts, vectors, strict=True)):
        db.add(DocumentChunk(
            audiobook_id=ab.id, classroom_id=ab.classroom_id, page_index=page_index,
            page_label=page_label, position=pos, kind=d.kind, language=d.language,
            section_title=d.section_title[:300], text=d.text, embedding=vec,
        ))
    db.commit()
    logger.info("Indexed page %s of %s: %d passages in %.2fs", page_label, ab.id, len(drafts),
                time.monotonic() - started)
    return section_title


def index_book_pages(db: Any, ab: Any, pages: list[Any], sections: list[Any]) -> None:
    """Index a typed book (``structure_extraction`` pages + sections) and store its pages."""
    from app.models.document_chunk import DocumentChunk
    from app.models.document_page import DocumentPage

    started = time.monotonic()
    db.query(DocumentChunk).filter(DocumentChunk.audiobook_id == ab.id).delete(synchronize_session=False)
    db.query(DocumentPage).filter(DocumentPage.audiobook_id == ab.id).delete(synchronize_session=False)

    starts: dict[int, str] = {}
    for sec in sections:
        starts[sec.start_page] = sec.title  # last heading that starts on a page wins
    topic = ""
    rows: list[tuple[Any, ChunkDraft]] = []
    for page in pages:
        db.add(DocumentPage(
            audiobook_id=ab.id, page_index=page.index, page_label=page.label, source="text",
            markdown=page.text, page_description="", legibility="clear",
        ))
        if page.index in starts:
            topic = starts[page.index]
        drafts, _ = chunk_page(page.text, "", topic)
        rows.extend((page, d) for d in drafts)

    vectors = _embed_or_none([embedding_text(d, ab.title, p.label) for p, d in rows])
    positions: dict[int, int] = {}
    for (page, d), vec in zip(rows, vectors, strict=True):
        pos = positions.get(page.index, 0)
        positions[page.index] = pos + 1
        db.add(DocumentChunk(
            audiobook_id=ab.id, classroom_id=ab.classroom_id, page_index=page.index,
            page_label=page.label, position=pos, kind=d.kind, language=d.language,
            section_title=d.section_title[:300], text=d.text, embedding=vec,
        ))
    db.commit()
    logger.info("Indexed %d pages of %s: %d passages in %.1fs", len(pages), ab.id, len(rows),
                time.monotonic() - started)


# --------------------------------------------------------------------------- #
# Search (async, API side)
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class SearchHit:
    page_index: int
    page_label: str
    kind: str
    language: str
    section_title: str
    text: str
    score: float


def keyword_query(question: str) -> str:
    """'What does range() do in loops?' -> 'range | loops' (any word may match)."""
    words = [w for w in re.findall(r"\w+", question.lower()) if len(w) > 1 and w not in _STOPWORDS]
    return " | ".join(dict.fromkeys(words))


_HYBRID_SQL = """
WITH vec AS (
    SELECT id, row_number() OVER (ORDER BY embedding <=> CAST(:qv AS vector)) AS r
    FROM document_chunks
    WHERE audiobook_id = :ab AND embedding IS NOT NULL AND :use_vec
    ORDER BY embedding <=> CAST(:qv AS vector)
    LIMIT :n
),
kw AS (
    SELECT id, row_number() OVER (ORDER BY ts_rank(to_tsvector('simple', text), q) DESC) AS r
    FROM document_chunks, to_tsquery('simple', :kq) AS q
    WHERE audiobook_id = :ab AND :kq <> '' AND to_tsvector('simple', text) @@ q
    ORDER BY ts_rank(to_tsvector('simple', text), q) DESC
    LIMIT :n
)
SELECT c.page_index, c.page_label, c.kind, c.language, c.section_title, c.text,
       COALESCE(1.0 / (:rrf + vec.r), 0) + COALESCE(1.0 / (:rrf + kw.r), 0) AS score
FROM document_chunks c
LEFT JOIN vec ON vec.id = c.id
LEFT JOIN kw ON kw.id = c.id
WHERE c.audiobook_id = :ab AND (vec.id IS NOT NULL OR kw.id IS NOT NULL)
ORDER BY score DESC, c.page_index, c.position
LIMIT :k
"""


async def search_passages(db: Any, audiobook_id: uuid.UUID, question: str, k: int = 5) -> list[SearchHit]:
    """Best passages of one audiobook for a question (hybrid meaning + words)."""
    from app.ai.embeddings import get_embedder

    qv: str | None = None
    try:
        vec = await asyncio.to_thread(lambda: get_embedder().embed_query(question))
        qv = "[" + ",".join(f"{x:.7g}" for x in vec) + "]"
    except Exception:
        logger.exception("Query embedding failed; using word search only")
    kq = keyword_query(question)
    if qv is None and not kq:
        return []
    use_vec = qv is not None
    qv = qv or "[" + ",".join(["0"] * 384) + "]"  # placeholder; ignored when use_vec is false
    result = await db.execute(sql_text(_HYBRID_SQL), {
        "ab": audiobook_id, "qv": qv, "use_vec": use_vec, "kq": kq, "n": CANDIDATES, "rrf": RRF_K, "k": k,
    })
    return [SearchHit(*row) for row in result.all()]
