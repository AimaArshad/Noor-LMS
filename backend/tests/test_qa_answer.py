"""Voice Q&A answers: routing by question type, sentence streaming with audio, voice intent."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from app.ai.qa import Passage
from app.services.qa_service import (
    AnswerSplitter,
    asks_first_mention,
    pages_in_question,
    speakable,
)
from app.services.voice_parser import parse_command
from tests.test_ocr_pipeline import (
    API,
    FakeOcr,
    FakeTTS,
    _create_ocr_audiobook,
    _run_build,
    _zip,
)


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #
def test_pages_in_question() -> None:
    assert pages_in_question("What happened on pages 64, 71 and 110?") == ["64", "71", "110"]
    assert pages_in_question("summarise pages 3 to 5") == ["3", "4", "5"]
    assert pages_in_question("what is on page 2") == ["2"]
    assert pages_in_question("what is a loop") == []


def test_first_mention_detection() -> None:
    assert asks_first_mention("Where is Dracula first mentioned?")
    assert asks_first_mention("when does the word kindness first appear")
    assert not asks_first_mention("what is kindness")


def _split(text: str, step: int) -> list[tuple[str, str]]:
    s = AnswerSplitter()
    out: list[tuple[str, str]] = []
    for i in range(0, len(text), step):
        out += s.feed(text[i : i + step])
    return out + s.finish()


@pytest.mark.parametrize("step", [1, 4, 50])
def test_splitter_sentences_and_whole_code(step: int) -> None:
    ans = (
        "On page 12, the loop prints numbers. It uses range to count from zero to two. Here is the code:\n"
        "```python\nfor i in range(3):\n    print(i)\n```\nThat is everything on page 12."
    )
    assert _split(ans, step) == [
        ("text", "On page 12, the loop prints numbers."),
        ("text", "It uses range to count from zero to two. Here is the code:"),
        ("code", "for i in range(3):\n    print(i)"),
        ("text", "That is everything on page 12."),
    ]


def test_speakable_removes_markdown() -> None:
    assert speakable("**Loops** repeat `code`.") == "Loops repeat code."


def test_question_is_an_ask_intent_but_commands_are_not() -> None:
    assert parse_command("what is on page 4?").intent == "ask"
    assert parse_command("explain the code on page 2").params["question"] == "explain the code on page 2"
    assert parse_command("go to page 4").intent == "go_page"
    assert parse_command("can you go faster").intent == "faster"
    assert parse_command("where am I").intent == "where_am_i"
    assert parse_command("what can you do").intent == "help"


# --------------------------------------------------------------------------- #
# Endpoint
# --------------------------------------------------------------------------- #
class FakeEngine:
    def __init__(self) -> None:
        self.passages: list[Passage] = []

    async def stream_answer(self, question: str, passages: list[Passage]) -> AsyncIterator[str]:
        self.passages = passages
        for piece in ["On page 12, the program ", "prints the numbers zero to two. ", "That is all."]:
            yield piece


async def _ready_book(client: AsyncClient) -> tuple[dict, str]:
    ctx, ab_id = await _create_ocr_audiobook(client, _zip(["p1.jpg", "p2.jpg", "p3.jpg"]), "notes.zip", "application/zip")
    await _run_build(ab_id, FakeOcr())
    return ctx, ab_id


async def _ask(client: AsyncClient, ctx: dict, ab_id: str, q: str, engine: FakeEngine) -> list[dict]:
    with patch("app.ai.qa.get_qa_engine", return_value=engine), patch(
        "app.services.tts_service.get_tts_service", return_value=FakeTTS()
    ):
        r = await client.post(f"{API}/audiobooks/{ab_id}/ask", json={"question": q}, headers=ctx["student"])
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


@pytest.mark.asyncio
async def test_page_question_uses_that_page_and_streams_spoken_sentences(client: AsyncClient) -> None:
    ctx, ab_id = await _ready_book(client)
    engine = FakeEngine()
    events = await _ask(client, ctx, ab_id, "What is on page 12?", engine)
    assert events[0]["type"] == "sources" and events[0]["route"] == "pages" and events[0]["pages"] == ["12"]
    assert {p.page_label for p in engine.passages} == {"12"}
    sentences = [e for e in events if e["type"] == "sentence"]
    assert [s["text"] for s in sentences] == ["On page 12, the program prints the numbers zero to two.", "That is all."]
    assert all(s["audio"] for s in sentences)  # base64 MP3 for each sentence
    assert events[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_first_mention_passages_are_in_page_order(client: AsyncClient) -> None:
    ctx, ab_id = await _ready_book(client)
    engine = FakeEngine()
    events = await _ask(client, ctx, ab_id, "Where are loops first mentioned?", engine)
    assert events[0]["route"] == "first"
    labels = [int(p.page_label) for p in engine.passages]
    assert labels == sorted(labels) and labels[0] == 11


@pytest.mark.asyncio
async def test_model_down_gives_a_spoken_apology(client: AsyncClient) -> None:
    from app.ai.ollama_client import OllamaError

    class Down(FakeEngine):
        async def stream_answer(self, question, passages):
            raise OllamaError("connection refused")
            yield ""  # pragma: no cover

    ctx, ab_id = await _ready_book(client)
    events = await _ask(client, ctx, ab_id, "what is a loop?", Down())
    assert events[-1]["type"] == "error"
    assert any(e["type"] == "sentence" and "not available" in e["text"] for e in events)


@pytest.mark.asyncio
async def test_ask_needs_membership_and_a_question(client: AsyncClient) -> None:
    ctx, ab_id = await _ready_book(client)
    r = await client.post(f"{API}/audiobooks/{ab_id}/ask", json={"question": ""}, headers=ctx["student"])
    assert r.status_code == 422
    r = await client.post(f"{API}/audiobooks/{ab_id}/ask", json={"question": "hi"})
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_voice_question_resolves_to_ask_action(client: AsyncClient) -> None:
    ctx, ab_id = await _ready_book(client)
    r = await client.post(
        f"{API}/voice/command", json={"text": "explain the code on page 12", "audiobook_id": ab_id}, headers=ctx["student"]
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"] == "ask" and body["action"] == "ask"
    assert body["question"] == "explain the code on page 12"
    assert body["target"]["audiobook_id"] == ab_id
