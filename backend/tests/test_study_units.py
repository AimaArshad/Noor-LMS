"""Unit tests (no database) for the study assistant and the extraction / TTS fixes."""

from __future__ import annotations

import io
import uuid
import zipfile

import pytest

from app.services.llm_service import (
    BaseLLMClient,
    LLMProviderError,
    LLMResult,
    LLMRouter,
    LLMUnavailableError,
    LlmBudgetExceededError,
    ensure_budget,
    strip_think,
)
from app.services.segmenter import TARGET_MAX, _split_sentences
from app.services.structure_extraction import ExtractionError, extract_structure
from app.services.study_service import _enough_overlap, bm25_rank, to_speakable, tokenize
from app.services.summary_service import split_for_llm
from app.services.voice_parser import parse_command


# ------------------------------------------------------------------ #
# Fake LLM clients
# ------------------------------------------------------------------ #
class FakeClient(BaseLLMClient):
    def __init__(self, name: str, *, fail: bool = False, max_chars: int = 100_000, configured: bool = True):
        self.name = name
        self.max_input_chars = max_chars
        self._fail = fail
        self._configured = configured
        self.calls = 0

    @property
    def model(self) -> str:
        return "fake"

    def is_configured(self) -> bool:
        return self._configured

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        self.calls += 1
        if self._fail:
            raise LLMProviderError(f"{self.name} down")
        return LLMResult(text=f"answer from {self.name}", provider=self.name, model="fake", tokens=10)


@pytest.fixture
def chat_order(monkeypatch):  # noqa: ANN001, ANN201
    from app.core.config import settings

    monkeypatch.setattr(settings, "LLM_CHAT_PROVIDERS", "groq,gemini,deepseek")
    monkeypatch.setattr(settings, "LLM_SUMMARY_PROVIDERS", "gemini,groq")
    return settings


async def test_router_falls_back_to_next_provider(chat_order) -> None:  # noqa: ANN001
    groq, gemini = FakeClient("groq", fail=True), FakeClient("gemini")
    router = LLMRouter({"groq": groq, "gemini": gemini})
    result = await router.complete("chat", "sys", "hello")
    assert result.provider == "gemini"
    assert groq.calls == 1 and gemini.calls == 1


async def test_router_skips_unconfigured_and_too_small(chat_order) -> None:  # noqa: ANN001
    router = LLMRouter(
        {
            "groq": FakeClient("groq", max_chars=10),
            "gemini": FakeClient("gemini", configured=False),
            "deepseek": FakeClient("deepseek"),
        }
    )
    assert (await router.complete("chat", "system", "a long prompt")).provider == "deepseek"


async def test_router_all_fail_raises_unavailable(chat_order) -> None:  # noqa: ANN001
    router = LLMRouter({"groq": FakeClient("groq", fail=True)})
    with pytest.raises(LLMUnavailableError):
        await router.complete("chat", "s", "u")
    with pytest.raises(LLMUnavailableError):
        await LLMRouter({}).complete("chat", "s", "u")


def test_router_order_per_task(chat_order) -> None:  # noqa: ANN001
    router = LLMRouter({"groq": FakeClient("groq", max_chars=24_000), "gemini": FakeClient("gemini", max_chars=600_000)})
    assert [c.name for c in router.providers_for("summary")] == ["gemini", "groq"]
    assert router.max_input_chars("summary") == 600_000
    assert router.min_input_chars("summary") == 24_000


def test_strip_think() -> None:
    assert strip_think("<think>reasoning...</think>Final answer.") == "Final answer."
    assert strip_think("<think>never closed") == ""


class _Redis:
    def __init__(self, used: int) -> None:
        self.used = used

    async def get(self, _key: str) -> str:
        return str(self.used)


async def test_budget(monkeypatch) -> None:  # noqa: ANN001
    from app.core.config import settings

    monkeypatch.setattr(settings, "LLM_DAILY_TOKEN_BUDGET", 1000)
    await ensure_budget(_Redis(100), uuid.uuid4(), 500)  # fits
    with pytest.raises(LlmBudgetExceededError):
        await ensure_budget(_Redis(900), uuid.uuid4(), 500)
    await ensure_budget(object(), uuid.uuid4(), 10**9)  # broken redis: fail open


# ------------------------------------------------------------------ #
# Retrieval + text helpers
# ------------------------------------------------------------------ #
def test_bm25_finds_relevant_chunk() -> None:
    fid = uuid.uuid4()
    chunks = [
        (fid, 0, "The French Revolution began in 1789 and changed politics in Europe."),
        (fid, 1, "Photosynthesis converts light energy into chemical energy in plants using chlorophyll."),
        (fid, 2, "Newton's laws describe motion, force and acceleration."),
    ]
    ranked = bm25_rank("What is photosynthesis in plants?", chunks)
    assert ranked and ranked[0][0] == 1
    assert _enough_overlap("What is photosynthesis in plants?", ranked[0][2])


def test_unrelated_question_is_not_grounded() -> None:
    fid = uuid.uuid4()
    chunks = [(fid, 0, "Photosynthesis converts light energy into chemical energy in plants.")]
    ranked = bm25_rank("Who won the football world cup in 2022 final match?", chunks)
    best = ranked[0][2] if ranked else 0
    assert not _enough_overlap("Who won the football world cup in 2022 final match?", best)


def test_tokenize_drops_stopwords_and_stems() -> None:
    assert tokenize("Explain the laws of motion") == ["law", "motion"]


def test_to_speakable_removes_markdown() -> None:
    raw = "## Key points\n- **Force** is mass times `acceleration`\n* Energy\n| a | b |"
    out = to_speakable(raw)
    for sym in ("#", "**", "`", "|", "- ", "* "):
        assert sym not in out
    assert "Force is mass times acceleration" in out


def test_split_for_llm_respects_size() -> None:
    text = ("This is a sentence about physics. " * 400).strip()
    parts = split_for_llm(text, 2_000)
    assert len(parts) > 1
    assert all(len(p) <= 2_000 for p in parts)
    assert "".join(parts).replace(" ", "") == text.replace(" ", "")


# ------------------------------------------------------------------ #
# Voice intents
# ------------------------------------------------------------------ #
@pytest.mark.parametrize(
    ("text", "intent", "params"),
    [
        ("summarize chapter three", "summarize", {"scope": "chapter", "chapter": 3, "mode": "brief"}),
        ("give me exam notes for this chapter", "summarize", {"scope": "current", "mode": "exam"}),
        ("summarize the book in detail", "summarize", {"scope": "document", "mode": "detailed", "book": None}),
        ("what is this chapter about", "summarize", {"scope": "current"}),
        ("exam notes for chapter two of biology", "summarize", {"chapter": 2, "book": "biology"}),
        ("what is photosynthesis", "ask", {"question": "what is photosynthesis"}),
        ("explain why objects fall faster", "ask", {}),
        ("how does blood go back to the heart", "ask", {}),
        ("question does light bend", "ask", {"question": "does light bend"}),
        # navigation still wins
        ("go to chapter 2", "go_chapter", {"chapter": 2}),
        ("where am i", "where_am_i", {}),
        ("what can you do", "help", {}),
        ("faster", "faster", {}),
        ("back 10 seconds", "backward", {"seconds": 10}),
    ],
)
def test_study_voice_intents(text: str, intent: str, params: dict) -> None:
    cmd = parse_command(text)
    assert cmd.intent == intent
    for key, value in params.items():
        assert cmd.params.get(key) == value


# ------------------------------------------------------------------ #
# Extraction fixes
# ------------------------------------------------------------------ #
def _make_pptx(slides: list[tuple[str, list[str]]]) -> bytes:
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    p = "http://schemas.openxmlformats.org/presentationml/2006/main"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("ppt/presentation.xml", "<presentation/>")
        for i, (title, lines) in enumerate(slides, start=1):
            body = "".join(f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in lines)
            xml = (
                f'<p:sld xmlns:a="{a}" xmlns:p="{p}"><p:cSld><p:spTree>'
                f'<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
                f"<p:txBody><a:p><a:r><a:t>{title}</a:t></a:r></a:p></p:txBody></p:sp>"
                f"<p:sp><p:txBody>{body}</p:txBody></p:sp>"
                f"</p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{i}.xml", xml)
    return buf.getvalue()


def test_pptx_extraction_slides_and_titles() -> None:
    mime = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    data = _make_pptx(
        [
            ("Cell Biology", ["Cells are the basic unit of life. " * 4]),
            ("Mitochondria", ["Mitochondria produce energy for the cell. " * 4]),
        ]
        + [(f"Slide title {n}", ["Filler text for slide. " * 3]) for n in range(3, 11)]
    )
    book = extract_structure(data, mime)
    assert len(book.pages) == 10
    assert [s.title for s in book.sections][:2] == ["Cell Biology", "Mitochondria"]
    assert "Mitochondria produce energy" in book.pages[1].text
    assert "PK" not in book.pages[0].text  # not the raw zip bytes


def test_binary_file_is_not_read_as_text() -> None:
    with pytest.raises(ExtractionError):
        extract_structure(b"\x89PNG\r\n\x1a\n" + b"\x00" * 500, "image/png")


def test_long_pdf_style_page_is_not_truncated() -> None:
    text = ("Dense textbook sentence number one about thermodynamics. " * 80).encode()
    book = extract_structure(text, "text/plain")
    total = sum(len(p.text) for p in book.pages)
    assert total >= len(text) - 100


def test_txt_bom_is_dropped() -> None:
    data = "\ufeffChapter 1 Intro\n".encode() + ("Some readable words here. " * 20).encode()
    book = extract_structure(data, "text/plain")
    assert "\ufeff" not in "".join(p.text for p in book.pages)


def test_docx_text_next_to_page_break_and_tables_kept() -> None:
    from docx import Document
    from docx.enum.text import WD_BREAK

    doc = Document()
    doc.add_paragraph("Opening paragraph with enough words to be meaningful. " * 5)
    para = doc.add_paragraph()
    para.add_run("Text before the break stays on page one.")
    para.add_run().add_break(WD_BREAK.PAGE)
    para.add_run("Text after the break starts page two.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Element"
    table.cell(0, 1).text = "Symbol"
    table.cell(1, 0).text = "Oxygen"
    table.cell(1, 1).text = "O"
    doc.add_paragraph("Closing paragraph. " * 10)
    buf = io.BytesIO()
    doc.save(buf)

    book = extract_structure(
        buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    pages = [p.text for p in book.pages]
    assert "Text before the break stays on page one." in pages[0]
    assert "Text after the break starts page two." in pages[1]
    assert "Oxygen; O." in "\n".join(pages)


def test_segmenter_wraps_sentence_without_punctuation() -> None:
    sentences = _split_sentences("word " * 2000)
    assert len(sentences) > 1
    assert all(len(s) <= TARGET_MAX for s in sentences)


# ------------------------------------------------------------------ #
# Provider response parsing (HTTP stubbed)
# ------------------------------------------------------------------ #
async def test_openai_compatible_parsing(monkeypatch) -> None:  # noqa: ANN001
    from app.services.llm_service import OpenAICompatibleClient

    sent: dict = {}

    async def fake_post(self, url, *, json, headers):  # noqa: ANN001, ANN202
        sent.update(url=url, json=json, headers=headers)
        return {"choices": [{"message": {"content": "<think>x</think>Groq says hi"}}], "usage": {"total_tokens": 42}}

    monkeypatch.setattr(OpenAICompatibleClient, "_post", fake_post)
    client = OpenAICompatibleClient("groq", "https://api.groq.com/openai/v1/", "key", "llama", 24_000)
    result = await client.complete("sys", "user", max_tokens=100)
    assert result.text == "Groq says hi" and result.tokens == 42
    assert sent["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer key"
    assert sent["json"]["max_tokens"] == 100 and sent["json"]["stream"] is False


async def test_gemini_parsing_and_empty_answer(monkeypatch) -> None:  # noqa: ANN001
    from app.services.llm_service import GeminiClient

    replies = [
        {"candidates": [{"content": {"parts": [{"text": "Gemini "}, {"text": "summary"}]}}],
         "usageMetadata": {"totalTokenCount": 7}},
        {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]},
    ]
    sent: dict = {}

    async def fake_post(self, url, *, json, headers):  # noqa: ANN001, ANN202
        sent.update(url=url, json=json)
        return replies.pop(0)

    monkeypatch.setattr(GeminiClient, "_post", fake_post)
    client = GeminiClient("https://generativelanguage.googleapis.com/v1beta", "key", "gemini-2.5-flash")
    result = await client.complete("sys", "user")
    assert result.text == "Gemini summary" and result.tokens == 7
    assert sent["url"].endswith("/models/gemini-2.5-flash:generateContent")
    assert sent["json"]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    with pytest.raises(LLMProviderError):
        await client.complete("sys", "user")


async def test_ollama_options_and_think_retry(monkeypatch) -> None:  # noqa: ANN001
    from app.services.llm_service import OllamaClient

    bodies: list[dict] = []

    async def fake_post(self, url, *, json, headers):  # noqa: ANN001, ANN202
        bodies.append(dict(json))
        if "think" in json:
            raise LLMProviderError('ollama: HTTP 400: {"error":"invalid option think"}')
        return {"message": {"content": "<think>hmm</think>Local answer"}, "prompt_eval_count": 3, "eval_count": 4}

    monkeypatch.setattr(OllamaClient, "_post", fake_post)
    client = OllamaClient("http://localhost:11434", "qwen3-vl:4b", 8192, True)
    result = await client.complete("sys", "user", max_tokens=55, json_mode=True)
    assert result.text == "Local answer" and result.tokens == 7
    assert bodies[-1]["options"] == {"num_ctx": 8192, "num_predict": 55, "temperature": 0.3}
    assert bodies[-1]["format"] == "json" and bodies[-1]["stream"] is False
    assert "think" not in bodies[-1]


# ------------------------------------------------------------------ #
# Summary map-reduce + general-knowledge answers (no DB needed)
# ------------------------------------------------------------------ #
class _Scripted(FakeClient):
    def __init__(self, max_chars: int) -> None:
        super().__init__("groq", max_chars=max_chars)
        self.prompts: list[str] = []

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        self.calls += 1
        self.prompts.append(user)
        assert len(system) + len(user) <= self.max_input_chars
        return LLMResult(text="**Notes** about the part.", provider="groq", model="fake", tokens=5)


async def test_long_document_is_summarized_map_reduce(chat_order) -> None:  # noqa: ANN001
    from app.services.summary_service import generate_summary_text

    client = _Scripted(max_chars=8_000)
    router = LLMRouter({"groq": client})
    source = "Atoms are made of protons, neutrons and electrons. " * 600  # ~30k chars
    text, provider = await generate_summary_text(router, None, uuid.uuid4(), "Chemistry", source, "exam")
    assert provider == "groq"
    assert client.calls > 2  # several parts + the final combine
    assert "Part 1 notes" in client.prompts[-1]  # final call combines the part notes
    assert "**" not in text


async def test_short_document_single_call(chat_order) -> None:  # noqa: ANN001
    from app.services.summary_service import generate_summary_text

    client = _Scripted(max_chars=50_000)
    router = LLMRouter({"groq": client})
    await generate_summary_text(router, None, uuid.uuid4(), "Bio", "Cells divide. " * 100, "brief")
    assert client.calls == 1


async def test_general_knowledge_answer_is_labelled(chat_order) -> None:  # noqa: ANN001
    from types import SimpleNamespace

    from app.services.study_service import OUTSIDE_MARKER, answer_question

    router = LLMRouter({"groq": FakeClient("groq")})
    user = SimpleNamespace(id=uuid.uuid4())
    result = await answer_question(None, None, router, user, "What is gravity?", [])  # type: ignore[arg-type]
    assert result.answer.startswith(OUTSIDE_MARKER)
    assert result.grounded is False and result.sources == []
