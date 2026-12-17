"""Cut one page into search passages (pure functions, no DB, no model).

Rules
-----
* A passage never crosses a page, so every answer can cite its page.
* A program (fenced code block) is always one whole passage, together with the
  sentence before it ("This program finds the largest number:"), which usually
  says what the code is for. That is what lets "which code finds the largest
  number?" find it.
* A picture/diagram/comic description is its own passage.
* Text is grouped by paragraph to about ``TARGET_CHARS``; very long paragraphs
  are split at sentence ends.
* Headings set the topic of the passages under them and are kept in the text,
  so a search for the topic name finds them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TARGET_CHARS = 800
MAX_CHARS = 1200
CONTEXT_CHARS = 300

_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)\s*([\w+#.-]*)\s*$")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(slots=True)
class ChunkDraft:
    kind: str            # text | code | picture
    text: str
    section_title: str = ""
    language: str = ""


def _split_long(paragraph: str) -> list[str]:
    if len(paragraph) <= MAX_CHARS:
        return [paragraph]
    parts, cur = [], ""
    for sentence in _SENTENCE_END_RE.split(paragraph):
        if cur and len(cur) + len(sentence) + 1 > TARGET_CHARS:
            parts.append(cur)
            cur = sentence
        else:
            cur = f"{cur} {sentence}".strip()
    if cur:
        parts.append(cur)
    # A single huge "sentence" (no punctuation) is cut hard.
    out: list[str] = []
    for p in parts:
        out.extend(p[i : i + MAX_CHARS] for i in range(0, len(p), MAX_CHARS))
    return out


def chunk_page(markdown: str, page_description: str = "", section_title: str = "") -> tuple[list[ChunkDraft], str]:
    """Return the passages of one page and the topic that is current at its end."""
    chunks: list[ChunkDraft] = []
    buf: list[str] = []
    buf_section = section_title
    last_paragraph = ""

    def flush(*, keep_bare_heading: bool = False) -> None:
        nonlocal buf
        if buf == [buf_section] and not keep_bare_heading:
            buf = []  # heading directly followed by another heading or code
            return
        if buf:
            chunks.append(ChunkDraft("text", "\n\n".join(buf).strip(), buf_section))
            buf = []

    def add_paragraph(par: str) -> None:
        nonlocal last_paragraph
        par = par.strip()
        if not par:
            return
        last_paragraph = par
        for piece in _split_long(par):
            if buf and sum(len(b) for b in buf) + len(piece) > TARGET_CHARS:
                flush()
            buf.append(piece)

    lines = markdown.splitlines()
    para: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        fence = _FENCE_RE.match(line)
        heading = _HEADING_RE.match(line)
        if fence:
            add_paragraph("\n".join(para))
            para = []
            flush()  # keep passages in page order
            lang = fence.group(2).lower()
            code: list[str] = []
            i += 1
            while i < len(lines) and not _FENCE_RE.match(lines[i]):
                code.append(lines[i])
                i += 1
            body = "\n".join(code).strip("\n")
            if body.strip():
                context = last_paragraph[-CONTEXT_CHARS:]
                text = f"{context}\n```{lang}\n{body}\n```" if context else f"```{lang}\n{body}\n```"
                chunks.append(ChunkDraft("code", text, section_title, lang))
            i += 1
            continue
        if heading:
            add_paragraph("\n".join(para))
            para = []
            flush()
            section_title = heading.group(1).strip()[:300]
            buf_section = section_title
            buf.append(section_title)  # topic name stays searchable
        elif not line.strip():
            add_paragraph("\n".join(para))
            para = []
        else:
            para.append(line)
        i += 1
    add_paragraph("\n".join(para))
    flush(keep_bare_heading=True)  # a heading at the end of a page still marks where the topic starts

    if page_description.strip():
        chunks.append(ChunkDraft("picture", f"Picture: {page_description.strip()}", section_title))
    return chunks, section_title
