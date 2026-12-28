import { describe, expect, it, vi } from "vitest";

import {
  createAssistantActions,
  NEED_DOCUMENT,
  NEED_QUESTION,
  type AssistantInput,
} from "@/features/study/assistantActions";

const base: AssistantInput = {
  fileId: "f1",
  withoutDocument: false,
  chapter: null,
  question: "Why?",
  language: "en",
};

function setup() {
  const api = {
    summarize: vi.fn(),
    ask: vi.fn(),
    askAndSpeak: vi.fn(),
    generateQuiz: vi.fn(),
  };
  const store = { set: vi.fn() };
  return { api, store, actions: createAssistantActions({ api, store }) };
}

describe("assistant actions", () => {
  it("Summarize calls summarize with the file and chapter", async () => {
    const { api, actions } = setup();
    api.summarize.mockResolvedValue({
      summary_text: "S",
      language: "en",
      truncated: true,
    });
    const r = await actions.summarize({ ...base, chapter: 2 });
    expect(api.summarize).toHaveBeenCalledWith(
      { file_id: "f1", chapter: 2, style: "brief", language: "en" },
      undefined,
    );
    expect(r).toEqual({ kind: "summary", text: "S", truncated: true });
  });

  it("Ask sends the file; 'ask without a document' omits it", async () => {
    const { api, actions } = setup();
    api.ask.mockResolvedValue({ answer: "A", grounded: true });
    await actions.ask(base);
    expect(api.ask.mock.calls[0][0]).toEqual({
      question: "Why?",
      file_id: "f1",
      language: "en",
    });
    api.ask.mockResolvedValue({
      answer: "This is outside the provided material. B",
      grounded: false,
    });
    const r = await actions.ask({ ...base, withoutDocument: true });
    expect(api.ask.mock.calls[1][0].file_id).toBeNull();
    expect(r).toMatchObject({ kind: "answer", outsideMaterial: true });
  });

  it("Ask works without choosing a document only when the toggle is on", async () => {
    const { api, actions } = setup();
    expect(await actions.ask({ ...base, fileId: null })).toEqual({
      kind: "error",
      text: NEED_DOCUMENT,
    });
    expect(api.ask).not.toHaveBeenCalled();
    expect(await actions.ask({ ...base, question: "  " })).toEqual({
      kind: "error",
      text: NEED_QUESTION,
    });
  });

  it("Play answer uses ask-and-speak", async () => {
    const { api, actions } = setup();
    const audio = new Blob(["x"]);
    api.askAndSpeak.mockResolvedValue({
      audio,
      answerText: "Spoken answer",
      grounded: true,
    });
    const r = await actions.playAnswer(base);
    expect(api.askAndSpeak.mock.calls[0][0]).toEqual({
      question: "Why?",
      file_id: "f1",
      language: "en",
    });
    expect(r).toEqual({
      kind: "audio",
      text: "Spoken answer",
      outsideMaterial: false,
      audio,
    });
  });

  it("Generate quiz sends the file and classroom", async () => {
    const { api, actions } = setup();
    api.generateQuiz.mockResolvedValue({
      quiz_id: "q",
      classroom_id: "c",
      is_practice: true,
      questions: [],
    });
    const r = await actions.generateQuiz(base, "c");
    expect(api.generateQuiz.mock.calls[0][0]).toMatchObject({
      file_id: "f1",
      num_questions: 5,
      classroom_id: "c",
    });
    expect(r).toEqual({ kind: "quiz", quizId: "q", classroomId: "c" });
  });

  it("failures become a short spoken sentence", async () => {
    const { api, actions } = setup();
    api.summarize.mockRejectedValue(new Error("boom"));
    const r = await actions.summarize(base);
    expect(r.kind).toBe("error");
  });
});
