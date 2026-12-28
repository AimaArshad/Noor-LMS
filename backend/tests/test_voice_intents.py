"""Study voice intents of POST /voice/command (parse only: no LLM is ever called)."""

from __future__ import annotations

import io
import uuid
from typing import Any

from httpx import AsyncClient

from app.models.audiobook import Audiobook, AudiobookSection
from app.models.audiobook_enums import AudiobookStatus
from app.services.voice_parser import parse_command
from tests.helpers import API, classroom_context

CMD = f"{API}/voice/command"


async def _book(client: AsyncClient, session_maker: Any, ctx: dict) -> tuple[uuid.UUID, uuid.UUID]:
    content = b"Chapter 1 Introduction\n" + b"Plants make food. " * 40
    up = await client.post(
        f"{API}/files/upload",
        headers=ctx["teacher"],
        files={"file": ("book.txt", io.BytesIO(content), "text/plain")},
        data={"classroom_id": str(ctx["cid"])},
    )
    assert up.status_code == 201, up.text
    fid = uuid.UUID(up.json()["id"])
    async with session_maker() as db:
        ab = Audiobook(
            classroom_id=ctx["cid"], file_id=fid, title="Biology", status=AudiobookStatus.READY,
            voice="en_US-lessac-medium", created_by=None,
        )
        db.add(ab)
        await db.flush()
        db.add(AudiobookSection(
            audiobook_id=ab.id, seq=0, level=1, number=2, title="Chapter 2", title_norm="chapter 2",
            start_page=0, end_page=5, first_segment_seq=None, last_segment_seq=None,
        ))
        await db.commit()
        return ab.id, fid


async def _say(client: AsyncClient, ctx: dict, text: str, **extra) -> dict:  # noqa: ANN003
    r = await client.post(CMD, json={"text": text, **extra}, headers=ctx["student"])
    assert r.status_code == 200, r.text
    return r.json()


async def test_summarize_file_and_chapter(client: AsyncClient, session_maker: Any) -> None:
    ctx = await classroom_context(client)
    ab_id, fid = await _book(client, session_maker, ctx)
    body = await _say(client, ctx, "summarize this file", audiobook_id=str(ab_id))
    assert body["action"] == "summarize_file" and body["params"]["file_id"] == str(fid)
    assert body["params"]["chapter"] is None and body["language"] == "en" and body["audio_url"] is None
    ch = await _say(client, ctx, "summarize chapter two", audiobook_id=str(ab_id))
    assert ch["action"] == "summarize_file" and ch["params"]["chapter"] == 2


async def test_ask_with_text_and_bare(client: AsyncClient, session_maker: Any) -> None:
    ctx = await classroom_context(client)
    ab_id, _ = await _book(client, session_maker, ctx)
    body = await _say(client, ctx, "ask a question about chapter two", audiobook_id=str(ab_id))
    assert body["action"] == "ask_question" and "chapter two" in body["params"]["question"]
    assert body["params"].get("awaiting_question") is None
    bare = await _say(client, ctx, "ask a question")
    assert bare["action"] == "ask_question" and bare["params"]["awaiting_question"] is True
    assert bare["reply_text"] == "What is your question?"


async def test_quiz_intents(client: AsyncClient, session_maker: Any) -> None:
    ctx = await classroom_context(client)
    ab_id, fid = await _book(client, session_maker, ctx)
    body = await _say(client, ctx, "quiz me on this", audiobook_id=str(ab_id))
    assert body["action"] == "generate_quiz" and body["params"]["num_questions"] == 5
    three = await _say(client, ctx, "quiz me with 3 questions", file_id=str(fid))
    assert three["params"]["num_questions"] == 3
    many = await _say(client, ctx, "quiz me with fifty questions", file_id=str(fid))
    assert many["params"]["num_questions"] == 10  # capped


async def test_nothing_open_asks_to_open_a_file(client: AsyncClient) -> None:
    ctx = await classroom_context(client)
    for text in ("summarize", "quiz me", "read the summary"):
        body = await _say(client, ctx, text)
        assert body["action"] == "none" and body["speech"] == "Please open a file or audiobook first."
        assert body["params"] == {}


async def test_file_id_is_used(client: AsyncClient) -> None:
    ctx = await classroom_context(client)
    fid = str(uuid.uuid4())
    body = await _say(client, ctx, "summarize this", file_id=fid)
    assert body["params"]["file_id"] == fid


async def test_read_summary_and_stop(client: AsyncClient) -> None:
    ctx = await classroom_context(client)
    read = await _say(client, ctx, "read the summary", file_id=str(uuid.uuid4()))
    assert read["action"] == "read_summary"
    stop = await _say(client, ctx, "stop reading")
    assert stop["action"] == "stop_speech"
    assert (await _say(client, ctx, "stop"))["intent"] == "stop"  # existing intent untouched


async def test_help_mentions_study_commands(client: AsyncClient) -> None:
    ctx = await classroom_context(client)
    speech = (await _say(client, ctx, "help"))["speech"].lower()
    for word in ("summarize", "ask", "quiz", "read the summary", "stop reading"):
        assert word in speech


async def test_language_is_echoed_or_defaults(client: AsyncClient) -> None:
    ctx = await classroom_context(client)
    ur = await _say(client, ctx, "help", language="ur")
    assert ur["language"] == "ur" and "commands" in ur["speech"].lower()
    assert (await _say(client, ctx, "help", language="fr"))["language"] == "en"
    assert (await _say(client, ctx, "help"))["language"] == "en"


def test_precedence_regressions() -> None:
    assert parse_command("go to chapter two").intent == "go_chapter"
    assert parse_command("next chapter").intent == "next_chapter"
    assert parse_command("pause").intent == "pause"
    assert parse_command("read").intent == "play"
    assert parse_command("what is photosynthesis").intent == "ask"


# ---------------------------------------------------------------------------
# Urdu (Urdu script and Roman Urdu) -> the same intents
# ---------------------------------------------------------------------------
import pytest  # noqa: E402


@pytest.mark.parametrize(
    ("text", "intent", "key", "value"),
    [
        ("khulasa sunao", "summarize", "scope", "document"),
        ("bab do ka khulasa", "summarize", "chapter", 2),
        ("باب دو کا خلاصہ سنائیں", "summarize", "chapter", 2),
        ("imtihan ke liye bab teen ka khulasa", "summarize", "mode", "exam"),
        ("khulasa parho", "read_summary", "mode", "brief"),
        ("sawal poochna hai", "ask", "awaiting_question", True),
        ("سوال پوچھنا ہے", "ask", "awaiting_question", True),
        ("photosynthesis kya hai", "ask", "question", "ask photosynthesis kya hai"[4:]),
        ("quiz banao", "generate_quiz", "num_questions", 5),
        ("teen sawal ka quiz banao", "generate_quiz", "num_questions", 3),
        ("parhna band karo", "stop_speech", None, None),
        ("madad", "help", None, None),
        ("agla bab", "next_chapter", None, None),
        ("bab teen kholo", "go_chapter", "chapter", 3),
        ("میں کہاں ہوں", "where_am_i", None, None),
    ],
)
def test_urdu_phrases_map_to_the_same_intents(text: str, intent: str, key: str | None, value: object) -> None:
    cmd = parse_command(text, "ur")
    assert cmd.intent == intent, (text, cmd)
    if key:
        assert cmd.params[key] == value


def test_urdu_script_is_detected_without_the_language_flag() -> None:
    assert parse_command("خلاصہ پڑھو").intent == "read_summary"


def test_roman_urdu_is_not_applied_in_english_mode() -> None:
    assert parse_command("madad").intent == "unknown"


async def test_urdu_reply_stays_english(client: AsyncClient) -> None:
    ctx = await classroom_context(client)
    body = await _say(client, ctx, "madad", language="ur")
    assert body["language"] == "ur" and body["intent"] == "help" and "commands" in body["speech"].lower()
