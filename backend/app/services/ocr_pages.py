"""Turn one OCR'd page (Markdown from the vision model) into audiobook input.

Pure functions only (no DB, no model calls) so they are fast to unit-test.

What the listener hears for a page
----------------------------------
* headings become chapters/topics (the segmenter announces them: "Topic. Loops.")
* body text, with Markdown symbols removed
* code read line by line with symbols spoken: "for i in range open bracket 3
  close bracket colon." Indentation is announced, since it matters in Python
* "[unclear]" words are spoken as "unclear word"
* a picture description: "Picture on this page: ..."
* a warning first when the page was hard to read
"""

from __future__ import annotations

import re

from app.ai.ocr import OcrPage
from app.services.structure_extraction import (
    TITLE_CHAR_CAP,
    Page,
    Section,
    _parse_chapter_number,
)

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)\s*([\w+#.-]*)\s*$")
_LIST_MARK_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_INLINE_MD_RE = re.compile(r"(\*\*|__|\*|_|`)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}")

UNREADABLE_PAGE = "This page could not be read."
HARD_TO_READ = "Note: parts of this page were hard to read."

# Order matters: multi-character operators before single characters.
_CODE_SYMBOLS: list[tuple[str, str]] = [
    ("==", " is equal to "), ("!=", " is not equal to "), ("<=", " less than or equal to "),
    (">=", " greater than or equal to "), ("+=", " plus equals "), ("-=", " minus equals "),
    ("*=", " times equals "), ("/=", " divide equals "), ("->", " returns "), ("=>", " arrow "),
    ("&&", " and "), ("||", " or "), ("++", " plus plus "), ("--", " minus minus "),
    ("**", " power "), ("//", " floor divide "),
    ("(", " open bracket "), (")", " close bracket "), ("[", " open square bracket "),
    ("]", " close square bracket "), ("{", " open curly bracket "), ("}", " close curly bracket "),
    ("=", " equals "), ("<", " less than "), (">", " greater than "), ("+", " plus "),
    ("-", " minus "), ("*", " times "), ("/", " divided by "), ("%", " modulo "),
    (":", " colon "), (";", " semicolon "), (",", " comma "), (".", " dot "),
    ('"', " quote "), ("'", " quote "), ("#", " hash "), ("!", " not "), ("&", " and "),
    ("|", " pipe "), ("^", " caret "), ("~", " tilde "), ("\\", " backslash "),
]


def _speak_symbols(line: str) -> str:
    out = line
    for sym, word in _CODE_SYMBOLS:
        out = out.replace(sym, word)
    return re.sub(r"\s+", " ", out).strip()


def code_to_speech(code: str, language: str = "") -> str:
    """Spoken form of a code block, one sentence per line, indentation announced."""
    lines = [ln.rstrip() for ln in code.splitlines() if ln.strip()]
    if not lines:
        return ""
    indents = sorted({len(ln) - len(ln.lstrip(" \t")) for ln in lines} - {0})
    unit = indents[0] if indents else 4
    spoken = [f"Code example{' in ' + language if language else ''}."]
    for ln in lines:
        depth = (len(ln) - len(ln.lstrip(" \t"))) // max(unit, 1)
        prefix = f"Indent {depth}, " if depth else ""
        spoken.append(f"{prefix}{_speak_symbols(ln.strip())}.")
    spoken.append("End of code.")
    return "\n".join(spoken)


def _clean_text_line(line: str) -> str:
    if _TABLE_SEP_RE.match(line):
        return ""
    line = _LIST_MARK_RE.sub("", line)
    line = _LINK_RE.sub(r"\1", line)
    line = line.replace("|", ", ").strip(" ,")
    line = _INLINE_MD_RE.sub("", line)
    line = line.replace("[unclear]", "unclear word")
    line = re.sub(r"^\s*>\s?", "", line)  # block quotes
    return line.strip()


def _ensure_sentence(line: str) -> str:
    """Add a full stop so the segmenter and TTS pause after headings-like lines."""
    return line if not line or line[-1] in ".!?:;" else f"{line}."


_HEADING_NUM_RE = re.compile(
    r"^(?:(?:chapter|unit|lesson|topic|section)\s+)?(\w+)\s*[.:)\-]\s*(.*)$", re.IGNORECASE
)


def _split_heading_number(title: str) -> tuple[int | None, str]:
    """"Chapter 2: Loops" -> (2, "Loops"); "Loops" -> (None, "Loops")."""
    m = _HEADING_NUM_RE.match(title)
    if m:
        number = _parse_chapter_number(m.group(1))
        rest = m.group(2).strip()
        if number is not None and rest:
            return number, rest
    return None, title


def page_label_for(ocr: OcrPage) -> str:
    return str(ocr.printed_page_number) if ocr.printed_page_number else str(ocr.page_index)


def ocr_page_to_book_parts(ocr: OcrPage, page_index: int) -> tuple[Page, list[Section]]:
    """Return the ``Page`` (speakable text) and the ``Section``s that start on it.

    ``page_index`` is the 0-based position in the upload.
    """
    sections: list[Section] = []
    spoken: list[str] = []

    if ocr.legibility == "unreadable" and not ocr.markdown.strip():
        spoken.append(UNREADABLE_PAGE)
    elif ocr.needs_review:
        spoken.append(HARD_TO_READ)

    in_code = False
    code_lang = ""
    code_buf: list[str] = []
    chars = sum(len(s) + 1 for s in spoken)

    for raw in ocr.markdown.splitlines():
        fence = _FENCE_RE.match(raw)
        if fence:
            if in_code:
                block = code_to_speech("\n".join(code_buf), code_lang)
                if block:
                    spoken.append(block)
                    chars += len(block) + 1
                in_code, code_buf, code_lang = False, [], ""
            else:
                in_code, code_lang = True, fence.group(2)
            continue
        if in_code:
            code_buf.append(raw)
            continue

        heading = _HEADING_RE.match(raw.strip())
        if heading:
            title = _clean_text_line(heading.group(2))[:TITLE_CHAR_CAP].strip()
            if title:
                number, title = _split_heading_number(title)
                sections.append(Section(
                    level=len(heading.group(1)), number=number, title=title,
                    start_page=page_index, text_offset=chars,
                ))
            continue

        line = _ensure_sentence(_clean_text_line(raw))
        if line:
            spoken.append(line)
            chars += len(line) + 1

    if in_code and code_buf:  # unclosed fence: still read it
        spoken.append(code_to_speech("\n".join(code_buf), code_lang))

    if ocr.page_description:
        spoken.append(f"Picture on this page: {_ensure_sentence(ocr.page_description.strip())}")

    page = Page(index=page_index, label=page_label_for(ocr), text="\n".join(spoken).strip())
    return page, sections
