"""Voice Q&A: find the right passages, stream a grounded answer, speak it sentence by sentence.

Flow (latency first)
--------------------
1. Retrieval (~0.1 s): pick passages for the question type
   * "what is on page 4", "pages 2 and 5", "pages 3 to 6"  -> those pages, in order
   * "where is X first mentioned / introduced"            -> best matches, in page order
   * everything else                                       -> hybrid search (meaning + words)
2. The answer model streams text. Each finished sentence is spoken with the
   book's own Piper voice and sent to the player at once, so the student hears
   the first sentence while the rest is still being written.
3. Code in an answer is shown as code and spoken line by line with symbols.

The model may use ONLY the passages (see ``app.ai.qa.SYSTEM_PROMPT``) and must
say when the answer is not in the document.
"""

from __future__ import annotations

import base64
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import select

from app.ai.qa import Passage
from app.services.indexing import search_passages

logger = logging.getLogger(__name__)

NOT_FOUND = "I could not find that in this document."
NOT_FOUND_UR = "مجھے یہ بات اس دستاویز میں نہیں ملی۔"
MAX_PAGE_PASSAGES = 10
MAX_CONTEXT_CHARS = 6000
SEARCH_K = 5
FIRST_SENTENCE_MIN = 25
SENTENCE_MIN = 60

_PAGES_RE = re.compile(
    r"(?:\bpages?|صفحات|صفحے|صفحہ)\s+((?:\d+)(?:\s*(?:,|،|and|&|to|through|-|–|سے|اور|تا)\s*\d+)*)",
    re.IGNORECASE,
)
_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_FIRST_RE = re.compile(
    r"\b(first|earliest)\b.*\b(mention|mentioned|appear|appears|appeared|shown|show|introduced|introduce|"
    r"seen|time|talk|discussed)\b|\bwhere\b.*\b(start|begin)s?\b"
    r"|پہلی\s*(?:بار|دفعہ|مرتبہ)|سب\s*سے\s*پہلے",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"[.!?۔؟](?:[\"')\]]*)\s")
_FENCE_RE = re.compile(r"^\s*```\s*([\w+#.-]*)\s*$")
_MD_RE = re.compile(r"(\*\*|__|`|^#+\s*|^\s*[-*]\s+)", re.MULTILINE)


# --------------------------------------------------------------------------- #
# Question routing (pure)
# --------------------------------------------------------------------------- #
def pages_in_question(question: str) -> list[str]:
    """'pages 3 to 5 and 9' -> ['3', '4', '5', '9'] (printed page labels)."""
    labels: list[str] = []
    for m in _PAGES_RE.finditer(question.translate(_URDU_DIGITS)):
        tokens = ["to" if t in ("سے", "تا") else t for t in re.findall(r"\d+|to|through|-|–|سے|تا", m.group(1))]
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok.isdigit():
                if i + 2 < len(tokens) and tokens[i + 1] in ("to", "through", "-", "–") and tokens[i + 2].isdigit():
                    a, b = int(tok), int(tokens[i + 2])
                    if 0 < b - a <= 20:
                        labels.extend(str(n) for n in range(a, b + 1))
                    else:
                        labels.extend([tok, tokens[i + 2]])
                    i += 3
                    continue
                labels.append(tok)
            i += 1
    return list(dict.fromkeys(labels))


def asks_first_mention(question: str) -> bool:
    return bool(_FIRST_RE.search(question))


def _to_passage(title: str, row: Any) -> Passage:
    kind = {"picture": "image_description"}.get(row.kind, row.kind)
    return Passage(document_title=title, page_label=row.page_label, text=row.text, kind=kind)


def _cap(passages: list[Passage]) -> list[Passage]:
    out, total = [], 0
    for p in passages:
        if out and total + len(p.text) > MAX_CONTEXT_CHARS:
            break
        out.append(p)
        total += len(p.text)
    return out


async def retrieve(db: Any, ab: Any, question: str) -> tuple[list[Passage], str]:
    """Passages for *question* and the route used ("pages" | "first" | "search")."""
    from app.models.document_chunk import DocumentChunk

    labels = pages_in_question(question)
    if labels:
        rows = (await db.execute(
            select(DocumentChunk)
            .where(DocumentChunk.audiobook_id == ab.id, DocumentChunk.page_label.in_(labels))
            .order_by(DocumentChunk.page_index, DocumentChunk.position)
            .limit(MAX_PAGE_PASSAGES * 2)
        )).scalars().all()
        if rows:
            return _cap([_to_passage(ab.title, r) for r in rows]), "pages"

    first = asks_first_mention(question)
    hits = await search_passages(db, ab.id, question, k=8 if first else SEARCH_K)
    if first:
        hits = sorted(hits, key=lambda h: h.page_index)
    return _cap([_to_passage(ab.title, h) for h in hits]), "first" if first else "search"


# --------------------------------------------------------------------------- #
# Streaming text -> speakable pieces (pure)
# --------------------------------------------------------------------------- #
class AnswerSplitter:
    """Cut streamed answer text into sentences; keep code blocks whole."""

    def __init__(self) -> None:
        self.buf = ""
        self.code: list[str] | None = None
        self.count = 0

    def feed(self, piece: str) -> list[tuple[str, str]]:
        """Return finished ("text" | "code", content) items."""
        self.buf += piece
        out: list[tuple[str, str]] = []
        while True:
            if self.code is not None:
                if "\n" not in self.buf:
                    return out
                line, self.buf = self.buf.split("\n", 1)
                if _FENCE_RE.match(line):
                    out.append(("code", "\n".join(self.code)))
                    self.code = None
                else:
                    self.code.append(line)
                continue
            fence_at = self.buf.find("```")
            if fence_at == -1:
                items, self.buf = self._sentences(self.buf, final=False)
                return out + items
            items, _ = self._sentences(self.buf[:fence_at], final=True)
            out += items
            self.buf = self.buf[fence_at:]
            if "\n" not in self.buf:
                return out  # wait for the rest of the fence line
            self.buf = self.buf.split("\n", 1)[1]
            self.code = []

    def finish(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if self.code is not None:
            if self.buf.strip():
                self.code.append(self.buf.rstrip())
            out.append(("code", "\n".join(self.code)))
            self.code, self.buf = None, ""
        items, _ = self._sentences(self.buf.replace("```", ""), final=True)
        self.buf = ""
        return out + items

    def _sentences(self, text: str, *, final: bool) -> tuple[list[tuple[str, str]], str]:
        out: list[tuple[str, str]] = []
        start = 0
        for m in _SENTENCE_END_RE.finditer(text):
            candidate = text[start : m.end()].strip()
            if len(candidate) >= (FIRST_SENTENCE_MIN if self.count == 0 else SENTENCE_MIN):
                out.append(("text", candidate))
                self.count += 1
                start = m.end()
        rest = text[start:]
        if final and rest.strip():
            out.append(("text", rest.strip()))
            self.count += 1
            rest = ""
        return out, rest


def speakable(text: str) -> str:
    """Remove Markdown symbols the model may still write."""
    return re.sub(r"\s+", " ", _MD_RE.sub("", text)).strip()


# --------------------------------------------------------------------------- #
# The answer stream
# --------------------------------------------------------------------------- #
async def answer_events(
    ab_id: uuid.UUID, question: str, passages: list[Passage], route: str, voice: str | None
) -> AsyncIterator[dict[str, Any]]:
    """NDJSON events: sources -> sentence* (with MP3) -> done (or error)."""
    from app.ai.ollama_client import OllamaError
    from app.ai.qa import get_qa_engine
    from app.services.ocr_pages import code_to_speech
    from app.services.tts_service import get_tts_service

    started = time.monotonic()
    yield {
        "type": "sources",
        "route": route,
        "pages": list(dict.fromkeys(p.page_label for p in passages)),
        "passages": [{"page_label": p.page_label, "kind": p.kind, "text": p.text[:400]} for p in passages],
    }

    tts = get_tts_service()
    engine = get_qa_engine()
    splitter = AnswerSplitter()
    full: list[str] = []
    first_logged = False

    async def emit(kind: str, content: str) -> dict[str, Any] | None:
        nonlocal first_logged
        spoken = code_to_speech(content) if kind == "code" else speakable(content)
        if not spoken:
            return None
        audio_b64 = ""
        try:
            audio_b64 = base64.b64encode(await tts.synthesize(spoken, voice=voice)).decode("ascii")
        except Exception:
            logger.exception("TTS failed for an answer sentence")
        if not first_logged:
            first_logged = True
            logger.info("Q&A %s: first sentence ready after %.1fs (%s)", ab_id, time.monotonic() - started, route)
        return {"type": "sentence", "kind": kind, "text": content, "audio": audio_b64}

    try:
        if not passages:
            from app.ai.urdu_tts import has_urdu

            pieces: AsyncIterator[str] = _single(NOT_FOUND_UR if has_urdu(question) else NOT_FOUND)
        else:
            pieces = engine.stream_answer(question, passages)
        async for piece in pieces:
            full.append(piece)
            for kind, content in splitter.feed(piece):
                event = await emit(kind, content)
                if event:
                    yield event
        for kind, content in splitter.finish():
            event = await emit(kind, content)
            if event:
                yield event
    except OllamaError as exc:
        logger.error("Q&A model error for %s: %s", ab_id, exc)
        msg = "The answer engine is not available right now. Please try again in a moment."
        event = await emit("text", msg)
        if event:
            yield event
        yield {"type": "error", "message": msg}
        return

    from app.ai.ollama_client import describe_timings

    timings = getattr(engine, "last_timings", None)
    logger.info(
        "Q&A %s answered in %.1fs (%d passages, %d chars; %s)", ab_id, time.monotonic() - started,
        len(passages), sum(len(p.text) for p in passages),
        describe_timings(timings) if timings else "no model timings",
    )
    yield {"type": "done", "answer": "".join(full).strip()}


async def _single(text: str) -> AsyncIterator[str]:
    yield text
