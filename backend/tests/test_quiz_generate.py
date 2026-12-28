"""LLM quiz generation (fake LLM, no network)."""

from __future__ import annotations

import json

import pytest_asyncio
from httpx import AsyncClient

from app.api.v1.routers import quizzes as quizzes_router
from app.main import app
from app.services.llm_service import LLMResult, LLMRouter, get_llm_router
from tests.helpers import API, classroom_context
from tests.test_study_units import FakeClient

GEN = f"{API}/quizzes/generate"
DOC = (b"Photosynthesis is the process by which green plants make food from sunlight, water and "
       b"carbon dioxide. Chlorophyll absorbs the light. Oxygen is released into the air.")

VALID = {
    "questions": [
        {"question": "What do plants make?", "options": ["Food", "Rock", "Metal"], "correct_index": 0,
         "explanation": "Plants make food."},
        {"question": "What is released?", "options": ["Oxygen", "Iron"], "correct_index": 0,
         "explanation": "Oxygen goes out."},
    ]
}


class Scripted(FakeClient):
    """Returns the queued outputs one by one (the last one repeats)."""

    def __init__(self, *outputs: str) -> None:
        super().__init__("groq")
        self.outputs = list(outputs)

    async def complete(self, system, user, *, max_tokens=1024, temperature=0.3, json_mode=False):  # noqa: ANN001
        self.calls += 1
        assert json_mode is True
        text = self.outputs[min(self.calls - 1, len(self.outputs) - 1)]
        return LLMResult(text=text, provider="groq", model="f", tokens=10)


def _use(*outputs: str) -> Scripted:
    fake = Scripted(*outputs)
    app.dependency_overrides[get_llm_router] = lambda: LLMRouter({"groq": fake})
    return fake


async def _doc(client: AsyncClient) -> tuple[dict, str]:
    ctx = await classroom_context(client)
    up = await client.post(
        f"{API}/files/upload", files={"file": ("bio.txt", DOC, "text/plain")}, headers=ctx["teacher"]
    )
    assert up.status_code == 201, up.text
    fid = up.json()["id"]
    r = await client.post(
        f"{API}/classrooms/{ctx['cid']}/materials",
        json={"title": "Bio", "attachments": [{"file_id": fid, "name": "bio.txt"}]},
        headers=ctx["teacher"],
    )
    assert r.status_code == 201, r.text
    return ctx, fid


def _body(fid: str, ctx: dict, **extra) -> dict:  # noqa: ANN003
    return {"file_id": fid, "classroom_id": str(ctx["cid"]), **extra}


@pytest_asyncio.fixture(autouse=True)
async def _no_leftover_overrides(client: AsyncClient):  # noqa: ANN001, ANN201
    yield


async def test_student_quiz_is_private_practice(client: AsyncClient) -> None:
    _use(json.dumps(VALID))
    ctx, fid = await _doc(client)
    resp = await client.post(GEN, json=_body(fid, ctx), headers=ctx["student"])
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["is_practice"] is True and len(data["questions"]) == 2
    qid = data["quiz_id"]
    # the creator can open and list it; nobody else can
    assert (await client.get(f"{API}/quizzes/{qid}", headers=ctx["student"])).status_code == 200
    for who in ("classmate", "teacher", "outsider"):
        assert (await client.get(f"{API}/quizzes/{qid}", headers=ctx[who])).status_code == 404, who
    mine = await client.get(f"{API}/classrooms/{ctx['cid']}/quizzes", headers=ctx["student"])
    other = await client.get(f"{API}/classrooms/{ctx['cid']}/quizzes", headers=ctx["classmate"])
    teacher = await client.get(f"{API}/classrooms/{ctx['cid']}/quizzes", headers=ctx["teacher"])
    assert [q["id"] for q in mine.json()["items"]] == [qid]
    assert other.json()["items"] == [] and teacher.json()["items"] == []


async def test_teacher_quiz_is_a_draft_in_the_normal_flow(client: AsyncClient) -> None:
    _use(json.dumps(VALID))
    ctx, fid = await _doc(client)
    resp = await client.post(GEN, json=_body(fid, ctx), headers=ctx["teacher"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["is_practice"] is False
    qid = resp.json()["quiz_id"]
    full = await client.get(f"{API}/quizzes/{qid}", headers=ctx["teacher"])
    assert full.status_code == 200 and full.json()["published"] is False
    assert len(full.json()["questions"]) == 2
    assert (await client.get(f"{API}/quizzes/{qid}", headers=ctx["student"])).status_code == 404  # draft


async def test_code_fenced_and_bare_array_are_accepted(client: AsyncClient) -> None:
    ctx, fid = await _doc(client)
    _use("```json\n" + json.dumps(VALID) + "\n```")
    assert (await client.post(GEN, json=_body(fid, ctx), headers=ctx["student"])).status_code == 201
    _use(json.dumps(VALID["questions"]))
    assert (await client.post(GEN, json=_body(fid, ctx), headers=ctx["student"])).status_code == 201


async def test_malformed_twice_is_422_and_retry_can_succeed(client: AsyncClient) -> None:
    ctx, fid = await _doc(client)
    fake = _use("not json at all")
    bad = await client.post(GEN, json=_body(fid, ctx), headers=ctx["student"])
    assert bad.status_code == 422 and "invalid quiz JSON" in bad.json()["error"]["message"]
    assert fake.calls == 2
    fake = _use("garbage", json.dumps(VALID))
    ok = await client.post(GEN, json=_body(fid, ctx), headers=ctx["student"])
    assert ok.status_code == 201 and fake.calls == 2


async def test_bad_correct_index_is_422(client: AsyncClient) -> None:
    ctx, fid = await _doc(client)
    broken = {"questions": [{"question": "Q?", "options": ["a", "b"], "correct_index": 5, "explanation": ""}]}
    _use(json.dumps(broken))
    assert (await client.post(GEN, json=_body(fid, ctx), headers=ctx["student"])).status_code == 422


async def test_missing_extraction_and_non_member(client: AsyncClient) -> None:
    ctx, fid = await _doc(client)
    _use(json.dumps(VALID))
    assert (await client.post(GEN, json=_body(fid, ctx), headers=ctx["outsider"])).status_code == 403
    tiny = await client.post(
        f"{API}/files/upload", files={"file": ("t.txt", b"hi there", "text/plain")}, headers=ctx["teacher"]
    )
    assert tiny.status_code == 201
    resp = await client.post(
        GEN, json={"file_id": tiny.json()["id"], "classroom_id": str(ctx["cid"])}, headers=ctx["teacher"]
    )
    assert resp.status_code == 422 and resp.json()["error"]["message"] == "extraction unavailable"


async def test_generate_and_speak_headers(client: AsyncClient, monkeypatch) -> None:  # noqa: ANN001
    ctx, fid = await _doc(client)
    fake = _use(json.dumps(VALID))

    class Provider:
        def default_voice(self) -> str:
            return "en_US-test"

    class FakeTTS:
        providers = [Provider()]
        spoken = ""

        async def synthesize(self, text: str, *, voice=None) -> bytes:  # noqa: ANN001
            FakeTTS.spoken = text
            return b"ID3fake"

    monkeypatch.setattr(quizzes_router, "get_tts_service", lambda: FakeTTS())
    resp = await client.post(f"{API}/quizzes/generate-and-speak", json=_body(fid, ctx), headers=ctx["student"])
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "audio/mpeg"
    assert resp.headers["x-tts-engine"] == "piper" and resp.headers["x-tts-voice"] == "en_US-test"
    assert resp.headers["x-quiz-id"]
    assert "Option 1: Food." in FakeTTS.spoken and fake.calls == 1
