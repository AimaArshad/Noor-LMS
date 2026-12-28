/**
 * What each button of the document assistant does (pure, dependency-injected so it can be
 * tested without a browser). The panel only wires state and focus around these.
 */
import * as studyApi from "@/api/study";
import { spokenError, type VoiceLang } from "@/api/study";
import { studyStore } from "@/features/study/studyStore";

export interface AssistantInput {
  fileId: string | null;
  /** "Ask without a document": questions are sent without a file. */
  withoutDocument: boolean;
  chapter: number | null;
  question: string;
  language: VoiceLang;
}

export type AssistantResult =
  | { kind: "summary"; text: string; truncated: boolean }
  | { kind: "answer"; question: string; text: string; outsideMaterial: boolean }
  | { kind: "quiz"; quizId: string; classroomId: string }
  | { kind: "audio"; text: string; outsideMaterial: boolean; audio: Blob }
  | { kind: "error"; text: string };

export interface AssistantDeps {
  api: Pick<
    typeof studyApi,
    "summarize" | "ask" | "askAndSpeak" | "generateQuiz"
  >;
  store: Pick<typeof studyStore, "set">;
}

export const defaultDeps: AssistantDeps = { api: studyApi, store: studyStore };

const fail = (error: unknown): AssistantResult => ({
  kind: "error",
  text: spokenError(error) ?? "Stopped.",
});

export const NEED_DOCUMENT = "Choose a document first.";
export const NEED_QUESTION = "Type or say your question first.";

export function createAssistantActions(deps: AssistantDeps = defaultDeps) {
  return {
    async summarize(
      input: AssistantInput,
      signal?: AbortSignal,
    ): Promise<AssistantResult> {
      if (!input.fileId) return { kind: "error", text: NEED_DOCUMENT };
      try {
        const r = await deps.api.summarize(
          {
            file_id: input.fileId,
            chapter: input.chapter,
            style: "brief",
            language: input.language,
          },
          signal,
        );
        deps.store.set({
          lastSummary: {
            fileId: input.fileId,
            text: r.summary_text,
            truncated: r.truncated,
          },
        });
        return {
          kind: "summary",
          text: r.summary_text,
          truncated: r.truncated,
        };
      } catch (error) {
        return fail(error);
      }
    },

    async ask(
      input: AssistantInput,
      signal?: AbortSignal,
    ): Promise<AssistantResult> {
      const question = input.question.trim();
      if (!question) return { kind: "error", text: NEED_QUESTION };
      if (!input.withoutDocument && !input.fileId)
        return { kind: "error", text: NEED_DOCUMENT };
      try {
        const r = await deps.api.ask(
          {
            question,
            file_id: input.withoutDocument ? null : input.fileId,
            language: input.language,
          },
          signal,
        );
        deps.store.set({
          lastAnswer: { question, answer: r.answer, grounded: r.grounded },
        });
        return {
          kind: "answer",
          question,
          text: r.answer,
          outsideMaterial: !r.grounded,
        };
      } catch (error) {
        return fail(error);
      }
    },

    async playAnswer(
      input: AssistantInput,
      signal?: AbortSignal,
    ): Promise<AssistantResult> {
      const question = input.question.trim();
      if (!question) return { kind: "error", text: NEED_QUESTION };
      if (!input.withoutDocument && !input.fileId)
        return { kind: "error", text: NEED_DOCUMENT };
      try {
        const r = await deps.api.askAndSpeak(
          {
            question,
            file_id: input.withoutDocument ? null : input.fileId,
            language: input.language,
          },
          signal,
        );
        deps.store.set({
          lastAnswer: { question, answer: r.answerText, grounded: r.grounded },
        });
        return {
          kind: "audio",
          text: r.answerText,
          outsideMaterial: !r.grounded,
          audio: r.audio,
        };
      } catch (error) {
        return fail(error);
      }
    },

    async generateQuiz(
      input: AssistantInput,
      classroomId: string,
      signal?: AbortSignal,
    ): Promise<AssistantResult> {
      if (!input.fileId) return { kind: "error", text: NEED_DOCUMENT };
      try {
        const r = await deps.api.generateQuiz(
          {
            file_id: input.fileId,
            chapter: input.chapter,
            num_questions: 5,
            language: input.language,
            classroom_id: classroomId,
          },
          signal,
        );
        return { kind: "quiz", quizId: r.quiz_id, classroomId: r.classroom_id };
      } catch (error) {
        return fail(error);
      }
    },
  };
}
