"""Printed Urdu pages read with Tesseract (offline, Apache-2.0), everything else with the vision model.

Why
---
The 4B vision model reads English and handwriting well, but on printed Urdu it
writes the letters of each word in the wrong order (چکر comes out as رکچ), so
the audio and the answers were wrong. Tesseract's Urdu model reads printed
Urdu (Naskh) almost perfectly in under 2 seconds a page, on the CPU.

How a page is routed
--------------------
1. Tesseract reads the page with the Urdu model. If it finds many Urdu words
   it is sure of, the page is printed Urdu and Tesseract's text is used.
   English pages, handwriting and hard scans give low confidence and go to the
   vision model exactly as before, so nothing changes for them.
2. English words in a mixed page: a second pass with Urdu + English models is
   used for each word the Urdu pass could not read as Urdu (Python, print).
3. Lines that look like program code become a fenced code block (read aloud
   symbol by symbol); larger text becomes a heading; "صفحہ 3" gives the page
   number.
4. If the page also has a drawing (ink outside the text), the vision model is
   asked only for a short picture description.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

from app.core.config import settings

logger = logging.getLogger("educonnect.ocr")

_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F]")
_ARABIC_LETTERS = re.compile(r"[\u0621-\u064A\u066E-\u06D3\u06D5\u06FA-\u06FF\u0750-\u077F]{2,}")
_URDU_WORD = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u200c-\u200f،۔؟:؛]+")
_LATIN = re.compile(r"[A-Za-z]")
_CODE_HINT = re.compile(r"[=():\[\]{}]|^\s*(def|for|while|if|else|elif|return|print|import|class)\b")
_PAGE_NO = re.compile(r"^\s*(?:صفحہ|page)\s*([0-9۰-۹]+)\s*$", re.IGNORECASE)
_BIDI_MARKS = re.compile(r"[\u200e\u200f\u202a-\u202e]")
_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")

MIN_SURE_WORDS = 8       # printed Urdu pages have far more; English pages and scans fail the mean
MIN_MEAN_CONF = 75.0     # printed Urdu ~90; English, handwriting and scans < 55
SURE_CONF = 80.0


@dataclass(slots=True)
class Word:
    text: str
    conf: float
    left: int
    top: int
    width: int
    height: int
    line_key: tuple[int, int, int]  # block, paragraph, line

    @property
    def right(self) -> int:
        return self.left + self.width

    def overlaps(self, other: Word) -> bool:
        x = min(self.right, other.right) - max(self.left, other.left)
        y = min(self.top + self.height, other.top + other.height) - max(self.top, other.top)
        return x > 0.3 * min(self.width, other.width) and y > 0


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def _tesseract_words(image_path: Path, langs: str) -> list[Word]:
    proc = subprocess.run(
        ["tesseract", str(image_path), "stdout", "-l", langs, "--psm", "6", "tsv"],
        capture_output=True, timeout=120, check=True,
    )
    reader = csv.DictReader(io.StringIO(proc.stdout.decode("utf-8", "replace")), delimiter="\t",
                            quoting=csv.QUOTE_NONE)
    words: list[Word] = []
    for row in reader:
        text = _BIDI_MARKS.sub("", row.get("text") or "").strip()
        if not text:
            continue
        words.append(Word(
            text=text, conf=float(row["conf"]), left=int(row["left"]), top=int(row["top"]),
            width=int(row["width"]), height=int(row["height"]),
            line_key=(int(row["block_num"]), int(row["par_num"]), int(row["line_num"])),
        ))
    return words


def is_sure_urdu(word: Word) -> bool:
    text = word.text.strip(",.;:!?'\"")
    return bool(_URDU_WORD.fullmatch(text)) and len(text) >= 2 and word.conf >= SURE_CONF


def looks_printed_urdu(words: list[Word]) -> bool:
    """Decide from the Urdu-model pass whether this page is printed Urdu."""
    urdu = [w for w in words if _URDU_WORD.fullmatch(w.text) and len(w.text) >= 2]
    if not urdu:
        return False
    mean = sum(w.conf for w in urdu) / len(urdu)
    return sum(is_sure_urdu(w) for w in urdu) >= MIN_SURE_WORDS and mean >= MIN_MEAN_CONF


@dataclass(slots=True)
class Line:
    words: list[Word]   # in reading order
    latin: bool = False  # an English or code line (read left to right)

    @property
    def top(self) -> int:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> int:
        return max(w.top + w.height for w in self.words)

    @property
    def text(self) -> str:
        joined = " ".join(w.text for w in self.words)
        if self.latin:
            return joined
        # Tesseract writes Latin punctuation in Urdu text: use the Urdu marks.
        joined = re.sub(r"(?<=[\u0600-\u06FF]),؛?\s*", "، ", joined).strip()
        return re.sub(r"(?<=[\u0600-\u06FF])\?", "؟", joined)


def _group(words: list[Word]) -> list[list[Word]]:
    """Tesseract's own lines, words kept in its reading order."""
    lines: dict[tuple[int, int, int], list[Word]] = {}
    for w in words:
        lines.setdefault(w.line_key, []).append(w)
    return list(lines.values())


def _v_overlap(a: Line, b: Line) -> float:
    inter = min(a.bottom, b.bottom) - max(a.top, b.top)
    return inter / max(1, min(a.bottom - a.top, b.bottom - b.top))


def merge_passes(urdu_pass: list[Word], mixed_pass: list[Word]) -> list[Line]:
    """Urdu words from the Urdu pass; English words and code lines from the Urdu + English pass.

    The Urdu + English model sometimes turns an Urdu word into Latin junk ("Joc"
    for عمل), so a Latin word is only used where the Urdu pass did NOT read
    Urdu letters in the same place.
    """
    lines = [Line(ws) for ws in _group(urdu_pass)]
    for mixed in _group(mixed_pass):
        mline = Line(mixed)
        if any(_LATIN.search(w.text) for w in mixed) and not any(_ARABIC.search(w.text) for w in mixed):
            # A whole English or code line: replace what the Urdu model made of it.
            lines = [ln for ln in lines if _v_overlap(ln, mline) < 0.5]
            lines.append(Line(sorted(mixed, key=lambda w: w.left), latin=True))
            continue
        for w in mixed:
            if not _LATIN.search(w.text):
                continue
            target = max(lines, key=lambda ln: _v_overlap(ln, Line([w])), default=None)
            if target is None or target.latin or _v_overlap(target, Line([w])) < 0.5:
                continue
            covered = [u for u in target.words if u.overlaps(w)]
            # Where the Urdu model read real Urdu letters, the Latin word is junk
            # (عمل -> "Joc"). Under a real English word it reads digits and symbols.
            sure_english = w.conf >= 88 and all(u.conf < 75 for u in covered)
            if any(_ARABIC_LETTERS.search(u.text) for u in covered) and not sure_english:
                continue
            if covered:
                at = target.words.index(covered[0])
                target.words = [u for u in target.words if u not in covered]
            else:  # right to left: before the first word that lies left of it
                at = next((i for i, u in enumerate(target.words) if u.right <= w.left + 4), len(target.words))
            target.words.insert(at, w)
    for ln in lines:
        if not ln.latin:
            ln.words = _english_runs_left_to_right(ln.words)
    return sorted(lines, key=lambda ln: ln.top)


def _english_runs_left_to_right(words: list[Word]) -> list[Word]:
    """In an Urdu line, "programming language" must stay in English order."""
    out: list[Word] = []
    run: list[Word] = []
    for w in [*words, None]:
        if w is not None and _LATIN.search(w.text):
            run.append(w)
            continue
        out.extend(sorted(run, key=lambda x: x.left))
        run = []
        if w is not None:
            out.append(w)
    return out


def _stroke_width(ink: Any, line: Line) -> float:
    """Average horizontal ink run in the line: bold headings have thicker strokes."""
    x0 = min(w.left for w in line.words)
    x1 = max(w.right for w in line.words)
    sub = ink[line.top: line.bottom, x0:x1]
    if sub.size == 0:
        return 0.0
    edges = int((sub[:, :-1] & ~sub[:, 1:]).sum())
    return float(sub.sum()) / max(edges, 1)


def lines_to_markdown(lines: list[Line], ink: Any | None = None) -> tuple[str, int | None]:
    """Lines -> Markdown paragraphs, headings and code blocks; also the printed page number."""
    printed: int | None = None
    kept: list[Line] = []
    for i, ln in enumerate(lines):
        m = _PAGE_NO.match(ln.text)
        if m and i in (0, len(lines) - 1):
            printed = int(m.group(1).translate(_URDU_DIGITS))
            continue
        if len(re.findall(r"[A-Za-z\u0621-\u064A\u066E-\u06D3\u06FA-\u06FF]", ln.text)) < 3:
            continue  # specks and stray marks read as "3 a"
        if not ln.latin and sum(w.conf for w in ln.words) / len(ln.words) < 55:
            continue  # a line the Urdu model could not read (marks, a drawing): leave it out
        kept.append(ln)
    if not kept:
        return "", printed

    strokes = [_stroke_width(ink, ln) if ink is not None else 0.0 for ln in kept]
    body = median(strokes)
    heads = {i for i, sw in enumerate(strokes) if body and sw >= 1.35 * body and len(kept[i].text) < 80}
    top_head = max(heads, key=lambda i: strokes[i], default=None)
    others = [strokes[i] for i in heads if i != top_head]
    gaps = [kept[i + 1].top - kept[i].bottom for i in range(len(kept) - 1)]
    normal_gap = median(gaps) if gaps else 0

    code_lines = [ln for ln in kept if ln.latin and _CODE_HINT.search(ln.text)]
    code_left = min((ln.words[0].left for ln in code_lines), default=0)
    char_w = median([w.width / max(len(w.text), 1) for ln in code_lines for w in ln.words] or [1.0])

    out: list[str] = []
    in_code = False
    for i, ln in enumerate(kept):
        is_code = ln.latin and bool(_CODE_HINT.search(ln.text))
        if is_code != in_code:
            out.extend(["", "```python"] if is_code else ["```", ""])
            in_code = is_code
        if in_code:  # Tesseract drops leading spaces: rebuild indentation from the position
            levels = round((ln.words[0].left - code_left) / (char_w * 4))
            out.append("    " * max(levels, 0) + ln.text)
            continue
        if i in heads:
            level = "#" if i == top_head and i == 0 and others and strokes[i] >= 1.25 * max(others) else "##"
            out.extend(["", f"{level} {ln.text}", ""])
            continue
        if i and gaps[i - 1] > 1.8 * max(normal_gap, 1):
            out.append("")
        out.append(ln.text)
    if in_code:
        out.append("```")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip(), printed


def has_drawing(image: Any, words: list[Word]) -> bool:
    """Dark ink outside every word box: a diagram, chart or picture on the page."""
    import numpy as np

    gray = np.asarray(image.convert("L"))
    ink = gray < 110
    for w in words:
        pad = max(6, w.height // 3)
        ink[max(0, w.top - pad): w.top + w.height + pad, max(0, w.left - pad): w.right + pad] = False
    # Ruled lines and code-box borders are thin and long; a drawing is a dense area.
    h, wdt = ink.shape
    cells = ink[: h - h % 32, : wdt - wdt % 32].reshape(h // 32, 32, wdt // 32, 32).mean(axis=(1, 3))
    return int((cells > 0.06).sum()) >= 12


def markdown_blocks(md: str) -> list[str]:
    """Paragraphs of the Markdown; a code block always stays in one piece."""
    blocks: list[str] = []
    cur: list[str] = []
    in_code = False
    for line in md.split("\n"):
        if line.startswith("```"):
            in_code = not in_code
        if not line.strip() and not in_code:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


class UrduAwareOcr:
    """Printed Urdu pages with Tesseract; all other pages with the vision model."""

    def __init__(self, vision: Any) -> None:
        self.vision = vision

    def read_urdu(self, image: bytes) -> tuple[list[Line], Any] | None:
        from PIL import Image

        img = Image.open(io.BytesIO(image))
        img.load()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "page.png"
            gray = img.convert("L")
            if gray.width < 1500:  # Tesseract reads best at ~300 dpi; page images are smaller
                scale = 1500 / gray.width
                gray = gray.resize((1500, round(gray.height * scale)), Image.LANCZOS)
            gray.save(path)
            try:
                urdu_pass = _tesseract_words(path, "urd")
                if not looks_printed_urdu(urdu_pass):
                    return None
                mixed_pass = _tesseract_words(path, "urd+eng")
            except (OSError, subprocess.SubprocessError) as exc:
                logger.warning("Tesseract failed, using the vision model: %s", exc)
                return None
        return merge_passes(urdu_pass, mixed_pass), gray

    def stream_page(self, image: bytes, page_index: int) -> Iterator[Any]:
        from app.ai.ocr import OcrPage

        found = self.read_urdu(image)
        if found is None:
            yield from self._vision_stream(image, page_index)
            return
        lines, img = found
        import numpy as np

        ink = np.asarray(img.convert("L")) < 128
        markdown, printed = lines_to_markdown(lines, ink)
        words = [w for ln in lines for w in ln.words]
        logger.info("Page %d is printed Urdu: read with Tesseract (%d words)", page_index, len(words))
        yield from markdown_blocks(markdown)
        description = ""
        if has_drawing(img, words) and hasattr(self.vision, "describe_picture"):
            try:
                description = self.vision.describe_picture(image)
            except Exception as exc:  # noqa: BLE001 - the text is still good without it
                logger.warning("Picture description failed on page %d: %s", page_index, exc)
        langs = ["python"] if "```python" in markdown else []
        yield OcrPage(page_index=page_index, markdown=markdown, page_description=description,
                      printed_page_number=printed, legibility="clear", code_languages=langs)

    def _vision_stream(self, image: bytes, page_index: int) -> Iterator[Any]:
        stream = getattr(self.vision, "stream_page", None)
        if stream is not None:
            yield from stream(image, page_index)
            return
        page = self.vision.read_page(image, page_index)
        if page.markdown:
            yield page.markdown
        yield page

    def read_page(self, image: bytes, page_index: int) -> Any:
        from app.ai.ocr import OcrPage

        result = None
        for item in self.stream_page(image, page_index):
            if isinstance(item, OcrPage):
                result = item
        assert result is not None
        return result


def wrap_with_urdu(vision: Any) -> Any:
    if settings.URDU_OCR_ENABLED and tesseract_available():
        return UrduAwareOcr(vision)
    return vision
