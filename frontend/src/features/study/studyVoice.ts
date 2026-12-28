/**
 * Voice handler for the study commands returned by POST /voice/command:
 *
 *   summarize_file  -> /accessibility/summarize, speak + remember the summary
 *   read_summary    -> speak the last summary (or say there is none)
 *   ask_question    -> ask for the question (and listen) or /accessibility/ask, speak the answer
 *   generate_quiz   -> /quizzes/generate, "Quiz ready", open the quiz runner
 *   stop_speech     -> cancel speech and audio, abort requests in flight
 *
 * Every path ends with something spoken: a success, an error, or a "stopped".
 * Pure logic with injected dependencies (see ``createStudyVoice``), so it is unit-tested
 * without a browser; ``StudyVoiceHandler`` wires it to the real app.
 */
import * as studyApi from "@/api/study";
import { spokenError, type SummaryStyle, type VoiceLang } from "@/api/study";
import { studyStore } from "@/features/study/studyStore";
import type { VoiceCommandResponse } from "@/voice/voiceClient";

/** Actions handled here (the voice provider does not speak their text itself). */
export const STUDY_ACTIONS = new Set([
  "summarize_file",
  "read_summary",
  "ask_question",
  "generate_quiz",
  "stop_speech",
]);

export const NO_SUMMARY = "There is no summary yet. Say summarize first.";

export interface StudyVoiceDeps {
  speak: (text: string) => void;
  /** Cancel speech synthesis and the server-voice fallback. */
  stopSpeech: () => void;
  /** Pause audiobook / answer audio that is playing. */
  pauseAudio: () => void;
  /** Resolves once nothing is being spoken (or after a short cap). */
  whenSilent: () => Promise<void>;
  /** Treat the next transcript as the question, then start listening. */
  listenForQuestion: () => void;
  navigate: (path: string) => void;
  /** Classroom of the page the student is on (for quizzes), if any. */
  currentClassroomId: () => string | null;
  api: Pick<typeof studyApi, "summarize" | "ask" | "generateQuiz">;
  store: Pick<typeof studyStore, "get" | "set">;
}

const STYLE: Record<string, SummaryStyle> = {
  brief: "brief",
  detailed: "detailed",
  exam: "detailed",
  simple: "simple",
};

const str = (v: unknown): string | null =>
  typeof v === "string" && v ? v : null;
const num = (v: unknown): number | null =>
  typeof v === "number" && Number.isFinite(v) ? v : null;
const lang = (cmd: VoiceCommandResponse): VoiceLang =>
  cmd.language === "ur" ? "ur" : "en";

export function createStudyVoice(deps: StudyVoiceDeps) {
  let controller: AbortController | null = null;

  /** Start a request; a newer request cancels the one before it. */
  const begin = (): AbortSignal => {
    controller?.abort();
    controller = new AbortController();
    return controller.signal;
  };

  const say = async (text: string, signal?: AbortSignal) => {
    await deps.whenSilent();
    if (signal?.aborted) return;
    deps.speak(text);
  };

  const fail = async (error: unknown) => {
    const message = spokenError(error);
    if (message) await say(message);
  };

  async function summarize(cmd: VoiceCommandResponse) {
    const signal = begin();
    const fileId = str(cmd.params?.file_id);
    deps.speak(cmd.speech || "Working on it.");
    try {
      const result = await deps.api.summarize(
        {
          file_id: fileId,
          chapter: num(cmd.params?.chapter),
          style: STYLE[str(cmd.params?.style) ?? "brief"] ?? "brief",
          language: lang(cmd),
        },
        signal,
      );
      deps.store.set({
        lastSummary: {
          fileId,
          text: result.summary_text,
          truncated: result.truncated,
        },
      });
      const note = result.truncated
        ? " This summary covers the beginning and end. Pick a chapter for more detail."
        : "";
      await say(result.summary_text + note, signal);
    } catch (error) {
      await fail(error);
    }
  }

  async function ask(cmd: VoiceCommandResponse) {
    if (cmd.params?.awaiting_question) {
      deps.speak(cmd.reply_text || "What is your question?");
      await deps.whenSilent();
      deps.listenForQuestion();
      return;
    }
    const question = str(cmd.params?.question);
    if (!question) {
      deps.speak("I didn't catch your question. Please try again.");
      return;
    }
    const signal = begin();
    deps.speak(cmd.speech || "Let me look that up.");
    try {
      const result = await deps.api.ask(
        { question, file_id: str(cmd.params?.file_id), language: lang(cmd) },
        signal,
      );
      deps.store.set({
        lastAnswer: {
          question,
          answer: result.answer,
          grounded: result.grounded,
        },
      });
      await say(result.answer, signal);
    } catch (error) {
      await fail(error);
    }
  }

  async function quiz(cmd: VoiceCommandResponse) {
    const fileId = str(cmd.params?.file_id);
    if (!fileId) {
      deps.speak("Please open a file or audiobook first.");
      return;
    }
    const signal = begin();
    deps.speak(cmd.speech || "Making your quiz. One moment.");
    try {
      const result = await deps.api.generateQuiz(
        {
          file_id: fileId,
          chapter: num(cmd.params?.chapter),
          num_questions: num(cmd.params?.num_questions) ?? 5,
          language: lang(cmd),
          classroom_id: deps.currentClassroomId(),
        },
        signal,
      );
      await say("Quiz ready.", signal);
      if (signal.aborted) return;
      deps.navigate(
        `/classes/${result.classroom_id}/quizzes/${result.quiz_id}`,
      );
    } catch (error) {
      await fail(error);
    }
  }

  function readSummary() {
    const last = deps.store.get().lastSummary;
    deps.speak(last ? last.text : NO_SUMMARY);
  }

  function stop() {
    controller?.abort();
    controller = null;
    deps.stopSpeech();
    deps.pauseAudio();
    deps.speak("Stopped.");
  }

  return {
    /** Returns true when the command was a study command (handled here). */
    async handle(cmd: VoiceCommandResponse): Promise<boolean> {
      switch (cmd.action) {
        case "summarize_file":
          await summarize(cmd);
          return true;
        case "read_summary":
          readSummary();
          return true;
        case "ask_question":
          await ask(cmd);
          return true;
        case "generate_quiz":
          await quiz(cmd);
          return true;
        case "stop_speech":
          stop();
          return true;
        default:
          return false;
      }
    },
    stop,
  };
}

/** Resolves when speech has finished (polls speechSynthesis), or after `maxMs`. */
export function whenSpeechSilent(maxMs = 8000): Promise<void> {
  return new Promise((resolve) => {
    const synth =
      typeof window !== "undefined" ? window.speechSynthesis : undefined;
    const started = Date.now();
    const check = () => {
      if (
        !synth ||
        (!synth.speaking && !synth.pending) ||
        Date.now() - started > maxMs
      )
        resolve();
      else window.setTimeout(check, 150);
    };
    window.setTimeout(check, 250); // let a just-queued utterance start
  });
}

export function pauseAllAudio(): void {
  document
    .querySelectorAll("audio, video")
    .forEach((el) => (el as HTMLMediaElement).pause());
}

/** /classes/:classroomId/... -> classroomId */
export function classroomIdFromPath(path: string): string | null {
  return /^\/classes\/([^/]+)/.exec(path)?.[1] ?? null;
}
