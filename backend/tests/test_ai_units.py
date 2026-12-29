"""Unit tests for the AI building blocks (no Ollama needed)."""

from __future__ import annotations

import json

import pytest

from app.ai import ollama_client
from app.ai.ocr import OCR_PROMPT, parse_ocr_response
from app.ai.qa import OllamaQaEngine, Passage, build_messages, format_passages


def test_chat_payload_keeps_model_loaded_and_forces_schema() -> None:
    payload = ollama_client.build_chat_payload(
        "m", [{"role": "user", "content": "hi"}], stream=False, json_schema={"type": "object"}, num_ctx=4096
    )
    assert payload["keep_alive"] == -1  # default "-1" -> number: stay loaded
    assert payload["format"] == {"type": "object"}
    assert payload["options"] == {"temperature": 0.1, "num_ctx": 4096}
    assert payload["stream"] is False


def test_user_message_encodes_images_as_base64() -> None:
    msg = ollama_client.user_message("read", images=[b"\x89PNG"])
    assert msg["images"] == ["iVBORw=="]
    assert "images" not in ollama_client.user_message("text only")


def test_stream_line_parsing() -> None:
    assert ollama_client._parse_stream_line(json.dumps({"message": {"content": "On page"}})) == "On page"
    assert ollama_client._parse_stream_line("") == ""
    assert ollama_client._parse_stream_line("not json") == ""
    with pytest.raises(ollama_client.OllamaError):
        ollama_client._parse_stream_line(json.dumps({"error": "model not found"}))


def test_ocr_prompt_asks_for_every_trailer_line() -> None:
    for key in ("@@PAGE_NUMBER:", "@@LEGIBILITY:", "@@CODE:", "@@PICTURE:"):
        assert key in OCR_PROMPT


def test_parse_ocr_response_cleans_bad_values() -> None:
    page = parse_ocr_response(
        {
            "markdown": "  # Loops\n\n```python\nfor i in range(3):\n    print(i)\n```  ",
            "page_description": "",
            "printed_page_number": 0,
            "legibility": "maybe",
            "code_languages": ["Python", " "],
        },
        page_index=2,
    )
    assert page.markdown.startswith("# Loops")
    assert page.printed_page_number is None
    assert page.legibility == "partly_unclear" and page.needs_review
    assert page.code_languages == ["python"]
    assert page.page_index == 2


def test_passages_are_numbered_with_page_and_kind() -> None:
    text = format_passages(
        [
            Passage("Dracula", "35", "Jonathan meets the Count."),
            Passage("X-Men", "64", "Apocalypse stands over the city.", kind="image_description"),
            Passage("Notes", "3", "print(1)", kind="code"),
        ]
    )
    assert "[1] Dracula, page 35:" in text
    assert "[2] X-Men, page 64 [picture]:" in text
    assert "[3] Notes, page 3 [code]:" in text


def test_messages_put_rules_in_system_and_question_last() -> None:
    msgs = build_messages("  Where does he first meet the Count? ", [Passage("Dracula", "35", "...")])
    assert msgs[0]["role"] == "system" and "ONLY the numbered passages" in msgs[0]["content"]
    assert msgs[1]["content"].endswith("Question: Where does he first meet the Count?")


async def test_no_passages_answers_not_found_without_calling_model() -> None:
    engine = OllamaQaEngine(client=None, model="unused")  # type: ignore[arg-type]
    engine.client = None  # would fail if called
    pieces = [p async for p in engine.stream_answer("anything", [])]
    assert pieces == ["I could not find that in this document."]
