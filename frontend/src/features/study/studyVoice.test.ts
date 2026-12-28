import { AxiosError, CanceledError, type AxiosResponse } from "axios";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  classroomIdFromPath,
  createStudyVoice,
  NO_SUMMARY,
  STUDY_ACTIONS,
} from "@/features/study/studyVoice";
import { studyStore } from "@/features/study/studyStore";
import type { VoiceCommandResponse } from "@/voice/voiceClient";

const cmd = (
  action: string,
  params: Record<string, unknown> = {},
  extra: Partial<VoiceCommandResponse> = {},
) =>
  ({
    intent: action,
    action,
    target: {
      audiobook_id: null,
      section_seq: null,
      segment_seq: null,
      page: null,
    },
    speech: "",
    params,
    language: "en",
    ...extra,
  }) as VoiceCommandResponse;

function httpError(status: number, code: string, message: string) {
  const response = {
    status,
    data: { error: { code, message } },
    headers: {},
    config: {},
  } as unknown as AxiosResponse;
  return new AxiosError(
    "failed",
    "ERR_BAD_REQUEST",
    undefined,
    undefined,
    response,
  );
}

function setup() {
  const spoken: string[] = [];
  const api = {
    summarize: vi.fn(),
    ask: vi.fn(),
    generateQuiz: vi.fn(),
  };
  const deps = {
    speak: vi.fn((t: string) => void spoken.push(t)),
    stopSpeech: vi.fn(),
    pauseAudio: vi.fn(),
    whenSilent: vi.fn(() => Promise.resolve()),
    listenForQuestion: vi.fn(),
    navigate: vi.fn(),
    currentClassroomId: vi.fn(() => "room-1"),
    api,
    store: studyStore,
  };
  return { voice: createStudyVoice(deps), deps, api, spoken };
}

beforeEach(() => studyStore.reset());

describe("summarize_file", () => {
  it("cues, calls the API with the params, remembers and speaks the summary", async () => {
    const { voice, api, spoken } = setup();
    api.summarize.mockResolvedValue({
      summary_text: "Plants make food.",
      language: "en",
      truncated: false,
    });
    await voice.handle(
      cmd(
        "summarize_file",
        { file_id: "f1", chapter: 2, style: "exam" },
        { speech: "Preparing exam notes." },
      ),
    );
    expect(api.summarize).toHaveBeenCalledWith(
      { file_id: "f1", chapter: 2, style: "detailed", language: "en" },
      expect.any(AbortSignal),
    );
    expect(spoken).toEqual(["Preparing exam notes.", "Plants make food."]);
    expect(studyStore.get().lastSummary).toMatchObject({
      fileId: "f1",
      text: "Plants make food.",
    });
  });

  it("says a working-on-it cue when the server sent none, and mentions truncation", async () => {
    const { voice, api, spoken } = setup();
    api.summarize.mockResolvedValue({
      summary_text: "Long book.",
      language: "en",
      truncated: true,
    });
    await voice.handle(cmd("summarize_file", { file_id: "f1" }));
    expect(spoken[0]).toBe("Working on it.");
    expect(spoken[1]).toContain("Pick a chapter for more detail");
  });
});

describe("read_summary", () => {
  it("speaks the last summary", async () => {
    const { voice, spoken } = setup();
    studyStore.set({
      lastSummary: { fileId: "f", text: "Saved summary.", truncated: false },
    });
    await voice.handle(cmd("read_summary"));
    expect(spoken).toEqual(["Saved summary."]);
  });

  it("says there is no summary yet", async () => {
    const { voice, spoken } = setup();
    await voice.handle(cmd("read_summary"));
    expect(spoken).toEqual([NO_SUMMARY]);
    expect(NO_SUMMARY).toBe("There is no summary yet. Say summarize first.");
  });
});

describe("ask_question", () => {
  it("awaiting_question: speaks the reply, then listens again", async () => {
    const { voice, deps, spoken } = setup();
    await voice.handle(
      cmd(
        "ask_question",
        { awaiting_question: true },
        { reply_text: "What is your question?" },
      ),
    );
    expect(spoken).toEqual(["What is your question?"]);
    expect(deps.whenSilent).toHaveBeenCalled();
    expect(deps.listenForQuestion).toHaveBeenCalledTimes(1);
  });

  it("asks with the resolved file and speaks the answer", async () => {
    const { voice, api, spoken } = setup();
    api.ask.mockResolvedValue({
      answer: "Chlorophyll absorbs light.",
      grounded: true,
    });
    await voice.handle(
      cmd("ask_question", { question: "What absorbs light?", file_id: "f1" }),
    );
    expect(api.ask).toHaveBeenCalledWith(
      { question: "What absorbs light?", file_id: "f1", language: "en" },
      expect.any(AbortSignal),
    );
    expect(spoken.at(-1)).toBe("Chlorophyll absorbs light.");
    expect(studyStore.get().lastAnswer?.grounded).toBe(true);
  });

  it("asks without a file when none is open", async () => {
    const { voice, api } = setup();
    api.ask.mockResolvedValue({
      answer: "This is outside the provided material. Paris.",
      grounded: false,
    });
    await voice.handle(
      cmd("ask_question", { question: "Capital of France?", file_id: null }),
    );
    expect(api.ask.mock.calls[0][0].file_id).toBeNull();
  });
});

describe("generate_quiz", () => {
  it("makes the quiz, says Quiz ready and opens the quiz runner", async () => {
    const { voice, api, deps, spoken } = setup();
    api.generateQuiz.mockResolvedValue({
      quiz_id: "qz",
      classroom_id: "room-9",
      is_practice: true,
      questions: [],
    });
    await voice.handle(
      cmd("generate_quiz", { file_id: "f1", chapter: null, num_questions: 3 }),
    );
    expect(api.generateQuiz).toHaveBeenCalledWith(
      {
        file_id: "f1",
        chapter: null,
        num_questions: 3,
        language: "en",
        classroom_id: "room-1",
      },
      expect.any(AbortSignal),
    );
    expect(spoken.at(-1)).toBe("Quiz ready.");
    expect(deps.navigate).toHaveBeenCalledWith("/classes/room-9/quizzes/qz");
  });
});

describe("stop_speech", () => {
  it("cancels speech and audio, aborts the request in flight, and confirms", async () => {
    const { voice, deps, api, spoken } = setup();
    let signal!: AbortSignal;
    api.summarize.mockImplementation(
      (_body, s: AbortSignal) =>
        new Promise((_resolve, reject) => {
          signal = s;
          s.addEventListener("abort", () => reject(new CanceledError()));
        }),
    );
    const pending = voice.handle(cmd("summarize_file", { file_id: "f1" }));
    await Promise.resolve();
    await voice.handle(cmd("stop_speech"));
    await pending;
    expect(signal.aborted).toBe(true);
    expect(deps.stopSpeech).toHaveBeenCalled();
    expect(deps.pauseAudio).toHaveBeenCalled();
    expect(spoken.at(-1)).toBe("Stopped."); // the aborted request stays silent
    expect(spoken.filter((t) => t === "Stopped.")).toHaveLength(1);
  });
});

describe("errors are always spoken", () => {
  it.each([
    [
      httpError(422, "extraction_unavailable", "extraction unavailable"),
      "I can't read this file yet.",
    ],
    [
      httpError(429, "llm_budget_exhausted", "x"),
      "The study assistant has used its monthly limit.",
    ],
    [httpError(429, "http_429", "x"), "Please wait a moment and try again."],
    [
      httpError(503, "llm_unavailable", "x"),
      "The study assistant is not available right now.",
    ],
    [httpError(403, "forbidden", "x"), "You don't have access to this file."],
  ])("summarize failure %#", async (error, sentence) => {
    const { voice, api, spoken } = setup();
    api.summarize.mockRejectedValue(error);
    await voice.handle(cmd("summarize_file", { file_id: "f1" }));
    expect(spoken.at(-1)).toBe(sentence);
  });

  it("question and quiz failures are spoken too", async () => {
    const { voice, api, spoken } = setup();
    api.ask.mockRejectedValue(httpError(503, "llm_unavailable", "x"));
    await voice.handle(cmd("ask_question", { question: "Why?" }));
    api.generateQuiz.mockRejectedValue(
      httpError(422, "http_422", "LLM returned invalid quiz JSON"),
    );
    await voice.handle(cmd("generate_quiz", { file_id: "f1" }));
    expect(spoken).toContain("The study assistant is not available right now.");
    expect(spoken.at(-1)).toBe(
      "I couldn't make a quiz from that. Please try again.",
    );
  });

  it("a quiz without an open file asks to open one", async () => {
    const { voice, spoken } = setup();
    await voice.handle(cmd("generate_quiz", {}));
    expect(spoken).toEqual(["Please open a file or audiobook first."]);
  });
});

describe("routing", () => {
  it("ignores commands that are not study commands", async () => {
    const { voice, deps } = setup();
    expect(await voice.handle(cmd("pause"))).toBe(false);
    expect(deps.speak).not.toHaveBeenCalled();
    expect([...STUDY_ACTIONS].sort()).toEqual(
      [
        "ask_question",
        "generate_quiz",
        "read_summary",
        "stop_speech",
        "summarize_file",
      ].sort(),
    );
  });

  it("finds the classroom in the page path", () => {
    expect(classroomIdFromPath("/classes/abc/study")).toBe("abc");
    expect(classroomIdFromPath("/audiobooks/xyz")).toBeNull();
  });
});
