"""Handwritten / scanned page OCR through a local vision-language model.

One streamed call per page returns everything the rest of the pipeline needs:

* ``markdown``            the page text, with ``#``/``##`` headings for titles the
                          model sees and code kept in fenced blocks (never split)
* ``page_description``    a short description of pictures, diagrams or comic
                          panels on the page, so a blind student can "see" them
* ``printed_page_number`` the number printed on the page, if any (books often
                          differ from the PDF page index)
* ``legibility``          how confident the model is, so unclear pages can be
                          flagged ("this page may contain errors") or reviewed

The provider is an interface (``OcrProvider``) so the engine can be swapped,
e.g. for a cloud model behind an admin switch, without touching callers.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.ai.ollama_client import OllamaClient, user_message
from app.core.config import settings

logger = logging.getLogger("educonnect.ocr")

Legibility = Literal["clear", "partly_unclear", "unreadable"]


@dataclass(slots=True)
class OcrPage:
    """Result of reading one page image."""

    page_index: int  # 1-based position in the upload
    markdown: str
    page_description: str = ""
    printed_page_number: int | None = None
    legibility: Legibility = "clear"
    code_languages: list[str] = field(default_factory=list)
    timings: dict[str, Any] = field(default_factory=dict)  # Ollama's timing fields, for logs

    @property
    def needs_review(self) -> bool:
        return self.legibility != "clear"


class OcrProvider(Protocol):
    """Anything that can turn a page image into ``OcrPage``.

    Providers may also offer ``stream_page(image, page_index)``, yielding
    Markdown chunks as they are read and then the final ``OcrPage``; the build
    uses it when present so speech starts before the page is finished.
    """

    def read_page(self, image: bytes, page_index: int) -> OcrPage: ...


# The model writes the page as plain Markdown, then four "@@" lines. Plain text
# (instead of a forced JSON schema) can be streamed: the first paragraph is
# spoken while the rest of the page is still being read.
OCR_PROMPT = """You are transcribing one page of a student's study material (handwritten notes, a scanned book page, or a comic page) for a blind student who will hear it read aloud.

First write every word on the page as Markdown, in reading order, exactly as written. Do not summarise, translate or correct facts.
* Use "# " for a chapter or main title and "## " for a topic heading, only when the page clearly shows one.
* Leave a blank line between paragraphs.
* Put any program code inside a fenced block with its language, e.g. ```python ... ```, keeping indentation and line breaks. Never split one program into pieces.
* Write maths in plain words or simple notation (x^2, a/b).
* Keep every word in the script it is written in: Urdu in Urdu script, English in English letters.
* Write [unclear] for a word you cannot read. Do not guess.
* Leave out page numbers, running headers and footers.
* Do not wrap the whole answer in a code block.

Then end with exactly these four lines:
@@PAGE_NUMBER: the page number printed on the page, or 0 if none is printed
@@LEGIBILITY: clear, partly_unclear or unreadable
@@CODE: programming languages of any code on the page, comma separated, or none
@@PICTURE: one to three sentences describing any picture, diagram, chart, table or comic panel (who appears, what happens, speech-bubble text), or none if the page is only text"""

PICTURE_PROMPT = """Describe only the pictures, diagrams, charts or tables on this page for a blind student, in one to three short sentences. Name the labels written in them. Do not copy the page's paragraphs. If there is no picture or diagram, answer exactly: none"""

FIRST_CHUNK_CHARS = 1     # speak the first finished paragraph straight away
NEXT_CHUNK_CHARS = 500    # then group paragraphs so speech stays natural
SOFT_BREAK_CHARS = 700    # split long runs of lines that have no blank line

_SENTENCE_END = ".!?۔؟"
LONG_LINE_CHARS = 900      # a reply with no line breaks is cut at a sentence end
# The same 4-150 characters written 6+ times in a row at the end of the reply:
# the model is stuck repeating itself (happens on dense non-Latin pages).
_LOOP_RE = re.compile(r"(.{4,150}?)(?:\s*\1){5,}\s*$", re.DOTALL)
LOOP_MIN_CHARS = 200


def is_looping(text: str) -> bool:
    m = _LOOP_RE.search(text[-1500:])
    return bool(m and len(m.group(0)) >= LOOP_MIN_CHARS)


_TRAILER_RE = re.compile(r"^\s*@@\s*([A-Z_]+)\s*:?\s*(.*)$")
_FENCE_LINE_RE = re.compile(r"^\s*(```|~~~)\s*([\w+#.-]*)\s*$")
_HEADING_LINE_RE = re.compile(r"^\s*#{1,6}\s+\S")


class PageTextStream:
    """Cut a streamed OCR reply into speakable chunks of whole paragraphs.

    * A chunk is only cut at a paragraph end, never inside a code block, so a
      program is always spoken in one piece.
    * Headings wait for the text under them.
    * Everything from the first ``@@`` line on is the trailer, not page text.
    * A ```markdown wrapper around the whole reply is removed.
    """

    def __init__(self) -> None:
        self._partial = ""            # text after the last newline
        self._block: list[str] = []   # lines of the paragraph being written
        self._ready: list[str] = []   # finished paragraphs not yet handed out
        self._all: list[str] = []     # every page-text line (for the stored Markdown)
        self._trailer: list[str] = []
        self._in_trailer = False
        self._in_code = False
        self._wrapped: bool | None = None  # None = first line not seen yet
        self._chunks_out = 0
        self._recent = ""  # tail of the raw reply, for loop detection
        self.cut_short = False  # True when the reply was stopped (loop or token cap)

    # -- feeding --------------------------------------------------------------
    def feed(self, piece: str) -> list[str]:
        self._partial += piece
        self._recent = (self._recent + piece)[-2000:]
        *lines, self._partial = self._partial.split("\n")
        if len(self._partial) > LONG_LINE_CHARS and not self._in_code:
            cut = max(self._partial.rfind(c) for c in _SENTENCE_END)
            if cut > 0:  # speak what is finished even if the model never breaks the line
                lines.append(self._partial[: cut + 1])
                self._partial = self._partial[cut + 1 :].lstrip()
        for line in lines:
            self._line(line)
        return self._take(final=False)

    def looping(self) -> bool:
        return not self._in_trailer and is_looping(self._recent)

    def stop_loop(self) -> list[str]:
        """End a reply that is repeating itself: drop the repeats, keep the rest."""
        self.cut_short = True
        self._partial = ""
        kept: list[str] = []
        for line in self._block:
            if not kept or line.strip() != kept[-1].strip():
                kept.append(line)
        if len(kept) != len(self._block):
            self._all = self._all[: len(self._all) - len(self._block)] + kept
            self._block = kept
        return self.finish()

    def finish(self) -> list[str]:
        if self._partial:
            self._line(self._partial)
            self._partial = ""
        self._end_block()
        return self._take(final=True)

    # -- results --------------------------------------------------------------
    @property
    def markdown(self) -> str:
        return "\n".join(self._all).strip()

    def trailer(self) -> dict[str, str]:
        out: dict[str, str] = {}
        key = ""
        for line in self._trailer:
            m = _TRAILER_RE.match(line)
            if m:
                key = m.group(1).upper()
                out[key] = m.group(2).strip()
            elif key and line.strip():  # a description that ran onto a new line
                out[key] = f"{out[key]} {line.strip()}".strip()
        return out

    # -- internals ------------------------------------------------------------
    def _line(self, line: str) -> None:
        if self._in_trailer:
            self._trailer.append(line)
            return
        if not self._in_code and line.lstrip().startswith("@@"):
            self._end_block()
            self._in_trailer = True
            self._trailer.append(line)
            return

        fence = _FENCE_LINE_RE.match(line)
        if self._wrapped is None:
            if not line.strip():
                return
            self._wrapped = bool(fence and fence.group(2).lower() in ("markdown", "md"))
            if self._wrapped:
                return
        if fence:
            if self._in_code:
                self._in_code = False
                self._add(line)
                self._end_block()
                return
            if self._wrapped and not fence.group(2):
                self._wrapped = False  # closing fence of the wrapper
                return
            self._end_block()
            self._in_code = True
            self._add(line)
            return
        if self._in_code:
            self._add(line)
            return
        if not line.strip():
            self._end_block()
            return
        self._add(line)
        block_len = sum(len(x) for x in self._block)
        if block_len >= SOFT_BREAK_CHARS and line.rstrip()[-1:] in _SENTENCE_END:
            self._end_block()

    def _add(self, line: str) -> None:
        self._block.append(line)
        self._all.append(line)

    def _end_block(self) -> None:
        if self._in_code:
            return  # a code block is only finished by its closing fence
        if self._block:
            self._ready.append("\n".join(self._block))
            self._block = []
        if self._all and self._all[-1] != "":
            self._all.append("")

    def _take(self, *, final: bool) -> list[str]:
        if not self._ready:
            return []
        content = [b for b in self._ready if not _is_heading_only(b)]
        size = sum(len(b) for b in content)
        need = FIRST_CHUNK_CHARS if self._chunks_out == 0 else NEXT_CHUNK_CHARS
        # Never end a chunk on a bare heading: it belongs with the text under it.
        if not final and (size < need or _is_heading_only(self._ready[-1])):
            return []
        chunk = "\n\n".join(self._ready)
        self._ready = []
        self._chunks_out += 1
        return [chunk]


def _is_heading_only(block: str) -> bool:
    return all(_HEADING_LINE_RE.match(ln) for ln in block.splitlines() if ln.strip())


def page_from_stream(stream: PageTextStream, page_index: int, timings: dict[str, Any] | None = None) -> OcrPage:
    """Final ``OcrPage`` once the whole reply has arrived."""
    t = stream.trailer()
    try:
        printed = int(re.sub(r"[^0-9]", "", t.get("PAGE_NUMBER", "")) or 0)
    except ValueError:
        printed = 0
    picture = t.get("PICTURE", "")
    if picture.strip().lower().rstrip(".") in ("none", "no", "n/a", "empty", ""):
        picture = ""
    langs = [x.strip() for x in t.get("CODE", "").split(",")]
    langs = [x for x in langs if x and x.lower() not in ("none", "no", "n/a")]
    page = parse_ocr_response(
        {
            "markdown": stream.markdown,
            "page_description": picture,
            "printed_page_number": printed,
            # A missing trailer is the model forgetting the footer, not a bad page.
            "legibility": t.get("LEGIBILITY", "clear").strip().lower().rstrip("."),
            "code_languages": langs,
        },
        page_index,
    )
    page.timings = dict(timings or {})
    if stream.cut_short and page.legibility == "clear":
        page.legibility = "partly_unclear"  # the end of the page may be missing
    return page


class OllamaVisionOcr:
    """Default local OCR engine: a Qwen3-VL model served by Ollama."""

    def __init__(self, client: OllamaClient | None = None, model: str | None = None) -> None:
        self.client = client or OllamaClient()
        self.model = model or settings.OCR_MODEL

    def stream_page(self, image: bytes, page_index: int) -> Iterator[str | OcrPage]:
        """Yield Markdown chunks as soon as each paragraph is read, then the final ``OcrPage``."""
        stats: dict[str, Any] = {}
        stream = PageTextStream()
        pieces = self.client.stream_chat(
            self.model,
            [user_message(OCR_PROMPT, images=[image])],
            on_done=stats.update,
            temperature=0.0,
            num_ctx=settings.OLLAMA_NUM_CTX,
            num_predict=settings.OCR_MAX_TOKENS,
        )
        for written, piece in enumerate(pieces, start=1):
            yield from stream.feed(piece)
            if written % 16 == 0 and stream.looping():
                logger.warning("OCR page %d: the model started repeating itself; stopped it", page_index + 1)
                close = getattr(pieces, "close", None)
                if close:
                    close()  # ends the request, so the model is free for the next page
                yield from stream.stop_loop()
                break
        else:
            yield from stream.finish()
            if stats.get("done_reason") == "length":
                stream.cut_short = True
                logger.warning("OCR page %d hit the %d-token limit", page_index + 1, settings.OCR_MAX_TOKENS)
        yield page_from_stream(stream, page_index, stats)

    def describe_picture(self, image: bytes) -> str:
        """Only the picture on a page (its text was read another way), in 1-3 sentences."""
        reply = "".join(self.client.stream_chat(
            self.model,
            [user_message(PICTURE_PROMPT, images=[image])],
            temperature=0.0,
            num_ctx=settings.OLLAMA_NUM_CTX,
            num_predict=200,
        )).strip()
        return "" if reply.strip().lower().rstrip(".") in ("none", "no", "") else reply

    def read_page(self, image: bytes, page_index: int) -> OcrPage:
        result: OcrPage | None = None
        for item in self.stream_page(image, page_index):
            if isinstance(item, OcrPage):
                result = item
        assert result is not None
        return result


def parse_ocr_response(data: dict[str, Any], page_index: int) -> OcrPage:
    """Validate the model's JSON defensively (pure; unit-testable)."""
    legibility = data.get("legibility")
    if legibility not in ("clear", "partly_unclear", "unreadable"):
        legibility = "partly_unclear"
    printed = data.get("printed_page_number")
    if not isinstance(printed, int) or printed <= 0:
        printed = None
    langs = [str(x).lower() for x in data.get("code_languages") or [] if str(x).strip()]
    return OcrPage(
        page_index=page_index,
        markdown=str(data.get("markdown") or "").strip(),
        page_description=str(data.get("page_description") or "").strip(),
        printed_page_number=printed,
        legibility=legibility,  # type: ignore[arg-type]
        code_languages=langs,
    )


def get_ocr_provider() -> OcrProvider:
    """The local vision model, with printed Urdu pages routed to Tesseract."""
    from app.ai.urdu_ocr import wrap_with_urdu

    return wrap_with_urdu(OllamaVisionOcr())
