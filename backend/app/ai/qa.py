"""Grounded question answering over a student's documents (the "A" in RAG).

Retrieval (finding passages) is built in step 3. This module is the answering
half: given passages that already carry their page numbers, the model answers
**only** from them, cites pages, and says so when the answer is not there.

Answers are streamed so the app can start speaking the first sentence while
the rest is still being written (latency target: first words within ~5 s).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

from app.ai.ollama_client import AsyncOllamaClient, Message
from app.core.config import settings


@dataclass(slots=True)
class Passage:
    """A retrieved chunk of a document, with where it came from."""

    document_title: str
    page_label: str  # printed page number if known, else the PDF page index, e.g. "64"
    text: str
    kind: str = "text"  # "text" | "code" | "image_description"


class QaEngine(Protocol):
    def stream_answer(self, question: str, passages: list[Passage]) -> AsyncIterator[str]: ...


SYSTEM_PROMPT = """You are Noor, a study assistant for blind and visually impaired students. Your answer will be read aloud.

Rules:
1. Use ONLY the numbered passages below for facts. Never use outside knowledge, even if you know the answer.
2. If the passages do not contain the answer, say exactly: "I could not find that in this document." Then stop.
3. Mention the page for each fact, naturally, e.g. "On page 64, ...".
4. Start with a direct answer in one or two sentences. Add detail only if the question asks for it. Keep the whole answer under about 120 words unless the student asks for more.
5. Write for listening: short sentences, no tables, no bullet symbols, no markdown, no emojis.
6. Passages are listed in page order when the question is about pages or about where something first appears; the earliest page is the first mention.
7. Code questions: say in one sentence what the code does and which problem it solves, then explain it step by step. If the student asks you to write code for a problem described in the passages, you may write it, inside one ```python block (or the language the passages use), then explain it briefly.
8. Passages marked [picture] describe images, diagrams or comic panels on that page; use them for questions about what is shown.
9. When asked to compare, name each item with its page, then give the differences.
10. Answer in the language of the question: Urdu (in Urdu script) for an Urdu question, English for an English question. Keep code, names and technical terms as written in the passages."""


def format_passages(passages: list[Passage]) -> str:
    """Number the passages and label each with its document and page (pure)."""
    lines: list[str] = []
    for i, p in enumerate(passages, start=1):
        tag = {"code": " [code]", "image_description": " [picture]"}.get(p.kind, "")
        lines.append(f"[{i}] {p.document_title}, page {p.page_label}{tag}:\n{p.text.strip()}")
    return "\n\n".join(lines)


def build_messages(question: str, passages: list[Passage]) -> list[Message]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"Passages:\n\n{format_passages(passages)}\n\nQuestion: {question.strip()}",
        },
    ]


class OllamaQaEngine:
    """Default local answer engine (same warm model as OCR unless configured otherwise)."""

    def __init__(self, client: AsyncOllamaClient | None = None, model: str | None = None) -> None:
        self.client = client or AsyncOllamaClient()
        self.model = model or settings.QA_MODEL
        #: Ollama's timing fields of the last answer (for the latency log).
        self.last_timings: dict[str, Any] = {}

    async def stream_answer(self, question: str, passages: list[Passage]) -> AsyncIterator[str]:
        if not passages:
            yield "I could not find that in this document."
            return
        self.last_timings = {}
        async for piece in self.client.stream_chat(
            self.model,
            build_messages(question, passages),
            on_done=self.last_timings.update,
            temperature=0.2,
            num_ctx=settings.OLLAMA_NUM_CTX,
        ):
            yield piece


def get_qa_engine() -> QaEngine:
    return OllamaQaEngine()
