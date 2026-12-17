"""Streaming OCR: paragraphs are handed out (and spoken) while the page is still being read."""

from __future__ import annotations

import json
from typing import Any

from app.ai import ollama_client
from app.ai.ocr import OcrPage, OllamaVisionOcr, PageTextStream, page_from_stream

REPLY = (
    "# Loops\n\n"
    "A loop repeats code. It stops when the condition is false.\n\n"
    "```python\nfor i in range(3):\n\n    print(i)\n```\n\n"
    "## While loops\n\n"
    "A while loop checks first.\n\n"
    "@@PAGE_NUMBER: 12\n"
    "@@LEGIBILITY: partly_unclear\n"
    "@@CODE: Python\n"
    "@@PICTURE: A flow chart of a loop\nwith a yes and a no arrow.\n"
)


def _feed_by_char(stream: PageTextStream, text: str) -> list[str]:
    out: list[str] = []
    for ch in text:  # worst case: one character per network piece
        out += stream.feed(ch)
    return out + stream.finish()


def test_first_paragraph_is_released_before_the_page_is_finished() -> None:
    stream = PageTextStream()
    early = stream.feed("# Loops\n\nA loop repeats code.\n\n")
    assert early == ["# Loops\n\nA loop repeats code."]  # heading kept with its text


def test_heading_alone_waits_for_its_text() -> None:
    stream = PageTextStream()
    assert stream.feed("# Loops\n\n") == []


def test_code_block_is_never_split_even_with_blank_lines() -> None:
    stream = PageTextStream()
    chunks = _feed_by_char(stream, REPLY)
    code_chunks = [c for c in chunks if "```python" in c]
    assert len(code_chunks) == 1
    assert "print(i)" in code_chunks[0] and code_chunks[0].count("```") == 2
    assert all("@@" not in c for c in chunks)
    assert "".join(chunks).replace("\n", "") == stream.markdown.replace("\n", "")


def test_trailer_becomes_page_fields() -> None:
    stream = PageTextStream()
    _feed_by_char(stream, REPLY)
    page = page_from_stream(stream, 3, {"eval_count": 5})
    assert page.printed_page_number == 12
    assert page.legibility == "partly_unclear"
    assert page.code_languages == ["python"]
    assert page.page_description == "A flow chart of a loop with a yes and a no arrow."
    assert page.markdown.startswith("# Loops") and "@@" not in page.markdown
    assert page.timings == {"eval_count": 5}


def test_markdown_wrapper_and_missing_trailer() -> None:
    stream = PageTextStream()
    chunks = _feed_by_char(stream, "```markdown\nJust some notes.\n```\n")
    assert chunks == ["Just some notes."]
    page = page_from_stream(stream, 1)
    assert page.legibility == "clear" and page.printed_page_number is None
    assert page.page_description == ""


def test_picture_none_and_text_without_blank_lines() -> None:
    stream = PageTextStream()
    lines = "".join(f"Line number {i} of handwritten notes goes here.\n" for i in range(40))
    chunks = _feed_by_char(stream, lines + "@@PAGE_NUMBER: 0\n@@LEGIBILITY: clear\n@@CODE: none\n@@PICTURE: none\n")
    assert len(chunks) >= 2  # long runs are still cut at sentence ends
    page = page_from_stream(stream, 1)
    assert page.page_description == "" and page.code_languages == []


class _FakeClient:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.kwargs: dict[str, Any] = {}

    def stream_chat(self, model: str, messages: list[Any], *, on_done: Any = None, **kw: Any):
        self.kwargs = kw
        for i in range(0, len(self.reply), 7):
            yield self.reply[i : i + 7]
        if on_done:
            on_done({"done": True, "eval_count": 100, "eval_duration": 10_000_000_000})


def test_ollama_ocr_streams_chunks_then_page() -> None:
    client = _FakeClient(REPLY)
    items = list(OllamaVisionOcr(client=client, model="m").stream_page(b"img", 1))  # type: ignore[arg-type]
    assert isinstance(items[-1], OcrPage)
    assert all(isinstance(x, str) for x in items[:-1]) and len(items) >= 2
    assert client.kwargs["temperature"] == 0.0 and client.kwargs["num_ctx"] > 0
    assert items[-1].timings["eval_count"] == 100


def test_warm_up_uses_same_context_as_requests() -> None:
    payload = ollama_client.warm_up_payload("m")
    assert payload["options"]["num_ctx"] == ollama_client.settings.OLLAMA_NUM_CTX
    assert payload["keep_alive"] == -1


def test_timing_summary() -> None:
    text = ollama_client.describe_timings({
        "load_duration": 0, "prompt_eval_count": 1100, "prompt_eval_duration": 40e9,
        "eval_count": 500, "eval_duration": 100e9,
    })
    assert "1100 tokens in 40.0s" in text and "5.0 tokens/s" in text


def test_stream_data_keeps_done_message() -> None:
    data = ollama_client._parse_stream_data(json.dumps({"done": True, "eval_count": 3}))
    assert data == {"done": True, "eval_count": 3}


def test_thread_setting_is_sent_on_every_call(monkeypatch) -> None:
    monkeypatch.setattr(ollama_client.settings, "OLLAMA_NUM_THREAD", 4)
    assert ollama_client.warm_up_payload("m")["options"]["num_thread"] == 4
    assert ollama_client.build_chat_payload("m", [], stream=True)["options"]["num_thread"] == 4
    monkeypatch.setattr(ollama_client.settings, "OLLAMA_NUM_THREAD", 0)
    assert "num_thread" not in ollama_client.build_chat_payload("m", [], stream=True)["options"]


def test_benchmark_word_comparison() -> None:
    from app.ai.ocr_benchmark import compare

    score, diffs = compare("A loop repeats code.", "A loop repeat code.")
    assert score < 100 and diffs == ["repeats  ->  repeat"]
    assert compare("Same words", "same, words")[0] == 100.0


# --------------------------------------------------------------------------- #
# Runaway replies (step 5d)
# --------------------------------------------------------------------------- #
def test_repeating_reply_is_detected() -> None:
    from app.ai.ocr import is_looping

    assert is_looping("پانی کا چکر " + "یہ عمل جاری رہتا ہے۔ " * 12)
    assert not is_looping("for i in range(3):\n    print(i)\n" * 2)
    assert not is_looping("A normal paragraph about loops and variables. " * 2)


def test_looping_page_is_stopped_and_flagged() -> None:
    from app.ai.ocr import OcrPage, OllamaVisionOcr

    closed: list[bool] = []

    def endless():
        try:
            yield "## عنوان\n\nپانی کا چکر وہ عمل ہے۔\n\n"
            while True:
                yield "یہ عمل جاری رہتا ہے۔\n"
        finally:
            closed.append(True)

    class Client:
        def stream_chat(self, *a, **kw):
            assert kw["num_predict"] > 0
            return endless()

    out = list(OllamaVisionOcr(client=Client()).stream_page(b"img", 0))
    page = out[-1]
    assert isinstance(page, OcrPage) and closed == [True]
    assert page.legibility == "partly_unclear"
    assert page.markdown.count("یہ عمل جاری رہتا ہے۔") == 1
    assert "پانی کا چکر" in page.markdown


def test_urdu_text_without_line_breaks_is_spoken_in_parts() -> None:
    from app.ai.ocr import PageTextStream

    s = PageTextStream()
    chunks = s.feed("پانی کا چکر ایک قدرتی عمل ہے۔ " * 40)  # ~1200 chars, no newline
    assert chunks, "a long Urdu line is cut at ۔ and spoken before the page ends"
