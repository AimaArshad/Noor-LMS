"""Handwritten / scanned page OCR through a local vision-language model.

One call per page returns everything the rest of the pipeline needs:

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

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.ai.ollama_client import OllamaClient, user_message
from app.core.config import settings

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

    @property
    def needs_review(self) -> bool:
        return self.legibility != "clear"


class OcrProvider(Protocol):
    """Anything that can turn a page image into ``OcrPage``."""

    def read_page(self, image: bytes, page_index: int) -> OcrPage: ...


# JSON schema the model's reply must follow (Ollama structured outputs).
OCR_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "markdown": {"type": "string"},
        "page_description": {"type": "string"},
        "printed_page_number": {"type": ["integer", "null"]},
        "legibility": {"type": "string", "enum": ["clear", "partly_unclear", "unreadable"]},
        "code_languages": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["markdown", "page_description", "printed_page_number", "legibility", "code_languages"],
}

OCR_PROMPT = """You are transcribing one page of a student's study material (handwritten notes, a scanned book page, or a comic page) for a blind student who will hear it read aloud.

Return JSON with these fields:
- "markdown": every word on the page, in reading order, exactly as written. Do not summarise, translate or correct facts.
  * Use "# " for a chapter or main title and "## " for a topic heading, only when the page clearly shows one.
  * Put any program code inside a fenced block with its language, e.g. ```python ... ```, keeping indentation and line breaks. Never split one program into pieces.
  * Write maths in plain words or simple notation (x^2, a/b).
  * Write [unclear] for a word you cannot read. Do not guess.
  * Leave out page numbers, running headers and footers.
- "page_description": one to three sentences describing any picture, diagram, chart, table or comic panel (who appears, what happens, speech-bubble text). Empty string if the page is only text.
- "printed_page_number": the page number printed on the page, or null.
- "legibility": "clear", "partly_unclear" or "unreadable".
- "code_languages": programming languages of any code on the page, e.g. ["python"]; empty list if none."""


class OllamaVisionOcr:
    """Default local OCR engine: a Qwen3-VL model served by Ollama."""

    def __init__(self, client: OllamaClient | None = None, model: str | None = None) -> None:
        self.client = client or OllamaClient()
        self.model = model or settings.OCR_MODEL

    def read_page(self, image: bytes, page_index: int) -> OcrPage:
        data = self.client.chat_json(
            self.model,
            [user_message(OCR_PROMPT, images=[image])],
            OCR_RESPONSE_SCHEMA,
            temperature=0.0,
            num_ctx=settings.OLLAMA_NUM_CTX,
        )
        return parse_ocr_response(data, page_index)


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
    """The configured OCR engine (only the local one exists today)."""
    return OllamaVisionOcr()
