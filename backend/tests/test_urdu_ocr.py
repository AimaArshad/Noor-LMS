"""Printed Urdu pages: Tesseract routing, word merging, Markdown layout (step 5e)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.ai import urdu_ocr
from app.ai.urdu_ocr import (
    Line,
    Word,
    lines_to_markdown,
    looks_printed_urdu,
    markdown_blocks,
    merge_passes,
)


def w(text: str, left: int, conf: float = 92.0, top: int = 100, line: int = 1, width: int = 60) -> Word:
    return Word(text, conf, left, top, width, 40, (1, 1, line))


def test_printed_urdu_is_detected_but_english_and_scans_are_not() -> None:
    urdu = [w("پانی", 900 - i * 70) for i in range(12)]
    assert looks_printed_urdu(urdu)
    assert not looks_printed_urdu([w("ابت", i * 70, conf=40) for i in range(30)])  # English under the Urdu model
    assert not looks_printed_urdu([w("موازن", i * 70, conf=50) for i in range(30)])  # handwriting-like scan


def test_latin_junk_over_real_urdu_is_ignored_but_english_words_are_kept() -> None:
    urdu_pass = [w("پانی", 900), w("عمل", 800), w("7٦", 700, conf=30), w("ہے", 600)]
    mixed_pass = [w("پانی", 900), w("Joc", 800), w("Python", 700), w("ہے", 600)]
    lines = merge_passes(urdu_pass, mixed_pass)
    assert lines[0].text == "پانی عمل Python ہے"


def test_english_phrase_keeps_english_word_order() -> None:
    urdu_pass = [w("ایک", 900), w("180", 760, conf=20), w("7۴", 640, conf=20), w("ہے", 500)]
    mixed_pass = [w("ایک", 900), w("language", 760), w("programming", 640), w("ہے", 500)]
    assert merge_passes(urdu_pass, mixed_pass)[0].text == "ایک programming language ہے"


def test_code_lines_become_an_indented_code_block_and_page_number_is_read() -> None:
    lines = [
        Line([w("مثال", 900, top=100)]),
        Line([w("for", 100, top=200, width=45), w("i", 160, top=200, width=15)], latin=True),
        Line([w("print(i)", 160, top=260, width=120)], latin=True),
        Line([w("صفحہ", 600, top=400), w("2", 540, top=400)]),
    ]
    lines[1].words.append(w("in", 190, top=200, width=30))
    lines[1].words.append(w("range(3):", 235, top=200, width=135))
    md, printed = lines_to_markdown(lines)
    assert printed == 2
    assert "```python\nfor i in range(3):\n    print(i)\n```" in md
    assert markdown_blocks(md)[1].startswith("```python")


def test_urdu_commas_are_used_in_urdu_lines() -> None:
    assert Line([w("پانی,", 900), w("ہوا", 800)]).text == "پانی، ہوا"


@pytest.mark.skipif(not urdu_ocr.tesseract_available(), reason="tesseract not installed")
def test_real_printed_mixed_page() -> None:
    class Vision:
        def stream_page(self, image, page_index):
            raise AssertionError("printed Urdu must not go to the vision model")

    image = (Path(__file__).parent / "urdu_mixed_page.png").read_bytes()
    page = urdu_ocr.UrduAwareOcr(Vision()).read_page(image, 1)
    assert "## باب 1: Python کا تعارف" in page.markdown
    assert "programming language" in page.markdown
    assert "طالب علم علی" in page.markdown
    assert 'print("Assalam o Alaikum")' in page.markdown


def test_other_pages_go_to_the_vision_model(monkeypatch) -> None:
    from app.ai.ocr import OcrPage

    monkeypatch.setattr(urdu_ocr.UrduAwareOcr, "read_urdu", lambda self, image: None)

    class Vision:
        def stream_page(self, image, page_index):
            yield "English text"
            yield OcrPage(page_index=page_index, markdown="English text")

    out = list(urdu_ocr.UrduAwareOcr(Vision()).stream_page(b"img", 3))
    assert out[0] == "English text" and out[-1].markdown == "English text"


def test_urdu_page_and_first_mention_questions() -> None:
    from app.services.qa_service import asks_first_mention, pages_in_question

    assert pages_in_question("صفحہ 2 پر کیا ہے؟") == ["2"]
    assert pages_in_question("صفحات ۱ سے ۳ کے بارے میں بتائیں") == ["1", "2", "3"]
    assert asks_first_mention("حمزہ کا ذکر پہلی بار کہاں ہوا؟")
