/**
 * Study-assistant API helpers (summarize, ask, ask-and-speak, generate quiz) and
 * `spokenError`, which turns any failure into one short sentence that is safe to read aloud.
 *
 * Backend: /accessibility/summarize, /accessibility/ask, /accessibility/ask-and-speak,
 * /quizzes/generate (see backend/app/api/v1/routers).
 */
import axios from "axios";

import { api } from "@/api/client";
import { getErrorCode, getErrorMessage, getStatus } from "@/api/errors";

export type VoiceLang = "en" | "ur";
export type SummaryStyle = "brief" | "detailed" | "simple";

/** AI calls can be slow (free tiers, long documents). */
const AI_TIMEOUT = 240_000;

export interface SummarizeBody {
  file_id?: string | null;
  text?: string | null;
  chapter?: number | null;
  language?: VoiceLang;
  style?: SummaryStyle;
}
export interface SummarizeResult {
  summary_text: string;
  language: string;
  /** True when only the beginning and end of a long document were summarized. */
  truncated: boolean;
}

export interface AskBody {
  question: string;
  /** The document the question is about; omit to ask without a document. */
  file_id?: string | null;
  classroom_id?: string | null;
  language?: VoiceLang;
}
export interface AskResult {
  answer: string;
  /** False when the answer is NOT from the documents ("outside the provided material"). */
  grounded: boolean;
}

export interface AskAndSpeakResult {
  audio: Blob;
  answerText: string;
  grounded: boolean;
}

export interface QuizBody {
  file_id: string;
  chapter?: number | null;
  num_questions?: number;
  difficulty?: "easy" | "medium" | "hard" | null;
  language?: VoiceLang;
  classroom_id?: string | null;
}
export interface QuizResult {
  quiz_id: string;
  classroom_id: string;
  is_practice: boolean;
  questions: {
    question: string;
    options: string[];
    correct_index: number;
    explanation: string;
  }[];
}

const clean = <T extends object>(body: T): T =>
  Object.fromEntries(
    Object.entries(body).filter(([, v]) => v !== undefined && v !== null),
  ) as T;

export async function summarize(
  body: SummarizeBody,
  signal?: AbortSignal,
): Promise<SummarizeResult> {
  const { data } = await api.post<SummarizeResult>(
    "/accessibility/summarize",
    clean(body),
    {
      timeout: AI_TIMEOUT,
      signal,
    },
  );
  return data;
}

export async function ask(
  body: AskBody,
  signal?: AbortSignal,
): Promise<AskResult> {
  const { data } = await api.post<AskResult>(
    "/accessibility/ask",
    clean(body),
    {
      timeout: AI_TIMEOUT,
      signal,
    },
  );
  return data;
}

/** Answer as Piper audio; the text comes from the `X-Answer-Text` header. */
export async function askAndSpeak(
  body: AskBody,
  signal?: AbortSignal,
): Promise<AskAndSpeakResult> {
  const res = await api.post<Blob>(
    "/accessibility/ask-and-speak",
    clean(body),
    {
      responseType: "blob",
      timeout: AI_TIMEOUT,
      signal,
    },
  );
  const header = String(res.headers["x-answer-text"] ?? "");
  let answerText = header;
  try {
    answerText = decodeURIComponent(header);
  } catch {
    /* keep the raw header */
  }
  return {
    audio: res.data,
    answerText,
    grounded: String(res.headers["x-grounded"]) !== "false",
  };
}

export async function generateQuiz(
  body: QuizBody,
  signal?: AbortSignal,
): Promise<QuizResult> {
  const { data } = await api.post<QuizResult>(
    "/quizzes/generate",
    clean(body),
    {
      timeout: AI_TIMEOUT,
      signal,
    },
  );
  return data;
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

/** True when the request was cancelled on purpose (stop reading / a newer request). */
export function isAbort(error: unknown): boolean {
  return (
    axios.isCancel(error) ||
    (error instanceof Error &&
      (error.name === "AbortError" || error.name === "CanceledError"))
  );
}

/**
 * One short sentence for the student. `null` means "say nothing": the request was cancelled on
 * purpose and the cancelling action already announced itself.
 */
export function spokenError(error: unknown): string | null {
  if (isAbort(error)) return null;
  const status = getStatus(error);
  const code = getErrorCode(error);
  const message = getErrorMessage(error, "").toLowerCase();

  if (status === undefined)
    return "I can't reach the server. Check your connection.";
  if (
    status === 422 &&
    (code === "extraction_unavailable" ||
      message.includes("extraction unavailable"))
  ) {
    return "I can't read this file yet.";
  }
  if (status === 422 && message.includes("invalid quiz")) {
    return "I couldn't make a quiz from that. Please try again.";
  }
  if (status === 429) {
    return code === "llm_budget_exhausted"
      ? "The study assistant has used its monthly limit."
      : "Please wait a moment and try again.";
  }
  if (status === 503) return "The study assistant is not available right now.";
  if (status === 403) return "You don't have access to this file.";
  if (status === 404) {
    return message.includes("chapter")
      ? "I couldn't find that chapter."
      : "I couldn't find that.";
  }
  return "Sorry, something went wrong. Please try again.";
}
