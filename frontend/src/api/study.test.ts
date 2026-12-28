import { AxiosError, CanceledError, type AxiosResponse } from "axios";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mockPost = vi.fn();
vi.mock("@/api/client", () => ({ api: { post: mockPost } }));

const { ask, askAndSpeak, generateQuiz, spokenError, summarize } =
  await import("@/api/study");

function httpError(status: number, code: string, message: string): AxiosError {
  const response = {
    status,
    data: { error: { code, message, details: null } },
    statusText: "",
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

beforeEach(() => mockPost.mockReset());

describe("API helpers", () => {
  it("summarize posts to /accessibility/summarize and drops empty fields", async () => {
    mockPost.mockResolvedValue({
      data: { summary_text: "S", language: "en", truncated: false },
    });
    const signal = new AbortController().signal;
    const r = await summarize(
      { file_id: "f1", chapter: null, style: "brief", language: "en" },
      signal,
    );
    expect(r.summary_text).toBe("S");
    const [url, body, config] = mockPost.mock.calls[0];
    expect(url).toBe("/accessibility/summarize");
    expect(body).toEqual({ file_id: "f1", style: "brief", language: "en" });
    expect(config.signal).toBe(signal);
  });

  it("ask posts to /accessibility/ask", async () => {
    mockPost.mockResolvedValue({ data: { answer: "A", grounded: true } });
    await ask({ question: "Why?", file_id: "f1" });
    expect(mockPost.mock.calls[0][0]).toBe("/accessibility/ask");
    expect(mockPost.mock.calls[0][1]).toEqual({
      question: "Why?",
      file_id: "f1",
    });
  });

  it("askAndSpeak reads the answer text from the header", async () => {
    const audio = new Blob(["x"], { type: "audio/mpeg" });
    mockPost.mockResolvedValue({
      data: audio,
      headers: {
        "x-answer-text": encodeURIComponent("Oxygen, mostly."),
        "x-grounded": "false",
      },
    });
    const r = await askAndSpeak({ question: "Q" });
    expect(mockPost.mock.calls[0][0]).toBe("/accessibility/ask-and-speak");
    expect(mockPost.mock.calls[0][2].responseType).toBe("blob");
    expect(r).toEqual({
      audio,
      answerText: "Oxygen, mostly.",
      grounded: false,
    });
  });

  it("generateQuiz posts to /quizzes/generate", async () => {
    mockPost.mockResolvedValue({
      data: {
        quiz_id: "q",
        classroom_id: "c",
        is_practice: true,
        questions: [],
      },
    });
    await generateQuiz({ file_id: "f", num_questions: 3 });
    expect(mockPost.mock.calls[0][0]).toBe("/quizzes/generate");
  });
});

describe("spokenError", () => {
  it.each([
    [
      httpError(422, "extraction_unavailable", "extraction unavailable"),
      "I can't read this file yet.",
    ],
    [
      httpError(429, "llm_budget_exhausted", "x"),
      "The study assistant has used its monthly limit.",
    ],
    [
      httpError(429, "http_429", "Too many requests"),
      "Please wait a moment and try again.",
    ],
    [
      httpError(503, "llm_unavailable", "x"),
      "The study assistant is not available right now.",
    ],
    [httpError(403, "forbidden", "no"), "You don't have access to this file."],
    [
      httpError(404, "chapter_not_found", "chapter not found"),
      "I couldn't find that chapter.",
    ],
    [
      httpError(500, "internal", "boom"),
      "Sorry, something went wrong. Please try again.",
    ],
    [
      new AxiosError("Network Error"),
      "I can't reach the server. Check your connection.",
    ],
  ])("maps %#", (error, expected) => {
    expect(spokenError(error)).toBe(expected);
  });

  it("is silent when the request was cancelled on purpose", () => {
    expect(spokenError(new CanceledError())).toBeNull();
    expect(spokenError(new DOMException("aborted", "AbortError"))).toBeNull();
  });
});
