/**
 * Document assistant (NotebookLM-style): pick a file, then summarize it, ask about it,
 * hear the answer, or make a quiz. Built for screen-reader and keyboard use:
 *  - every control has a visible label (and so an accessible name), all are native elements;
 *  - progress, results and errors appear in one polite live region;
 *  - focus moves to the result heading when a result arrives;
 *  - nothing plays until the user presses a button, and no meaning depends on color.
 */
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { getErrorMessage } from "@/api/errors";
import { ErrorAlert } from "@/components/common/ErrorAlert";
import { Button } from "@/components/ui/button";
import { studyApi, type StudySource } from "@/features/study/api";
import {
  createAssistantActions,
  type AssistantInput,
  type AssistantResult,
} from "@/features/study/assistantActions";
import { useStudyState } from "@/features/study/studyStore";
import { useVoice } from "@/voice/VoiceProvider";

export const TRUNCATED_NOTE =
  "This summary covers the beginning and end. Pick a chapter for more detail.";
export const OUTSIDE_NOTE = "This answer is outside the provided material.";

type Status = "idle" | "loading" | "done";

export interface AssistantViewProps {
  files: StudySource[];
  fileId: string;
  chapter: string;
  question: string;
  withoutDocument: boolean;
  status: Status;
  /** Short sentence for the live region ("Working on it…", "Summary ready."). */
  message: string;
  result: AssistantResult | null;
  playing: boolean;
  /** Language the student speaks to the voice commands. */
  language: "en" | "ur";
  onLanguage: (lang: "en" | "ur") => void;
  onFile: (id: string) => void;
  onChapter: (value: string) => void;
  onQuestion: (value: string) => void;
  onToggleWithout: (value: boolean) => void;
  onSummarize: () => void;
  onAsk: () => void;
  onAskByVoice: () => void;
  onPlayAnswer: () => void;
  onGenerateQuiz: () => void;
  headingRef?: React.Ref<HTMLHeadingElement>;
}

const resultTitle = (r: AssistantResult | null): string =>
  r?.kind === "summary"
    ? "Summary"
    : r?.kind === "answer" || r?.kind === "audio"
      ? "Answer"
      : r?.kind === "quiz"
        ? "Quiz"
        : "Result";

/** Presentational part (no hooks that need providers): easy to render in tests. */
export function DocumentAssistantView(p: AssistantViewProps) {
  const ids = {
    file: useId(),
    chapter: useId(),
    question: useId(),
    without: useId(),
    hint: useId(),
    lang: useId(),
  };
  const busy = p.status === "loading";
  const noFile = !p.withoutDocument && !p.fileId;

  return (
    <section aria-labelledby={`${ids.file}-title`} className="space-y-5">
      <h2 id={`${ids.file}-title`} className="text-lg font-semibold">
        Document assistant
      </h2>

      <div className="space-y-1">
        <label htmlFor={ids.lang} className="text-sm font-medium">
          Voice language
        </label>
        <select
          id={ids.lang}
          className="h-10 w-full max-w-xs rounded-md border border-input bg-background px-3 text-sm"
          value={p.language}
          onChange={(e) => p.onLanguage(e.target.value === "ur" ? "ur" : "en")}
        >
          <option value="en">English</option>
          <option value="ur">Urdu (اردو)</option>
        </select>
      </div>

      <div className="grid gap-4 sm:grid-cols-[1fr_9rem]">
        <div className="space-y-1">
          <label htmlFor={ids.file} className="text-sm font-medium">
            Document
          </label>
          <select
            id={ids.file}
            className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
            value={p.fileId}
            onChange={(e) => p.onFile(e.target.value)}
            disabled={p.withoutDocument}
          >
            <option value="">Choose a document…</option>
            {p.files.map((f) => (
              <option key={f.file_id} value={f.file_id}>
                {f.title}
              </option>
            ))}
          </select>
          {p.files.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No documents in this class yet. You can still ask without a
              document.
            </p>
          ) : null}
        </div>
        <div className="space-y-1">
          <label htmlFor={ids.chapter} className="text-sm font-medium">
            Chapter number (optional)
          </label>
          <input
            id={ids.chapter}
            type="number"
            min={1}
            inputMode="numeric"
            className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
            value={p.chapter}
            onChange={(e) => p.onChapter(e.target.value)}
            disabled={p.withoutDocument}
          />
        </div>
      </div>

      <div
        className="flex flex-wrap gap-2"
        role="group"
        aria-label="Document actions"
      >
        <Button
          type="button"
          onClick={p.onSummarize}
          disabled={busy || noFile || p.withoutDocument}
        >
          Summarize
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={p.onGenerateQuiz}
          disabled={busy || noFile || p.withoutDocument}
        >
          Generate quiz
        </Button>
      </div>

      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          p.onAsk();
        }}
      >
        <div className="space-y-1">
          <label htmlFor={ids.question} className="text-sm font-medium">
            Ask a question
          </label>
          <input
            id={ids.question}
            type="text"
            className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
            value={p.question}
            onChange={(e) => p.onQuestion(e.target.value)}
            aria-describedby={ids.hint}
          />
          <p id={ids.hint} className="text-sm text-muted-foreground">
            Press Enter to ask. The answer comes from the chosen document unless
            you ask without a document.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <input
            id={ids.without}
            type="checkbox"
            className="h-4 w-4"
            checked={p.withoutDocument}
            onChange={(e) => p.onToggleWithout(e.target.checked)}
          />
          <label htmlFor={ids.without} className="text-sm">
            Ask without a document
          </label>
        </div>
        <div
          className="flex flex-wrap gap-2"
          role="group"
          aria-label="Question actions"
        >
          <Button type="submit" disabled={busy}>
            Ask
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={p.onAskByVoice}
            disabled={busy}
          >
            Ask by voice
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={p.onPlayAnswer}
            disabled={busy && !p.playing}
          >
            {p.playing ? "Stop audio" : "Play answer"}
          </Button>
        </div>
      </form>

      <div className="rounded-md border p-4">
        <h3
          ref={p.headingRef}
          tabIndex={-1}
          className="text-base font-semibold outline-none focus-visible:ring-2"
        >
          {resultTitle(p.result)}
        </h3>
        <div
          role="status"
          aria-live="polite"
          aria-atomic="false"
          className="mt-2 space-y-2 text-sm"
        >
          {p.message ? <p>{p.message}</p> : null}
          {p.result && p.result.kind !== "error" && p.result.kind !== "quiz" ? (
            <>
              {p.result.kind === "summary" ||
              p.result.kind === "answer" ||
              p.result.kind === "audio" ? (
                <p className="whitespace-pre-wrap">{p.result.text}</p>
              ) : null}
              {p.result.kind === "summary" && p.result.truncated ? (
                <p className="rounded-md border border-dashed p-2">
                  Note: {TRUNCATED_NOTE}
                </p>
              ) : null}
              {(p.result.kind === "answer" || p.result.kind === "audio") &&
              p.result.outsideMaterial ? (
                <p className="rounded-md border border-dashed p-2">
                  Note: {OUTSIDE_NOTE}
                </p>
              ) : null}
            </>
          ) : null}
        </div>
        {p.result?.kind === "error" ? (
          <ErrorAlert message={p.result.text} className="mt-2" />
        ) : null}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Container
// ---------------------------------------------------------------------------

export function DocumentAssistantPanel({
  classroomId,
}: {
  classroomId: string;
}) {
  const navigate = useNavigate();
  const voice = useVoice();
  const actions = useRef(createAssistantActions()).current;
  const sources = useQuery({
    queryKey: ["study", "sources", classroomId],
    queryFn: () => studyApi.sources(classroomId),
  });

  const [fileId, setFileId] = useState("");
  const [chapter, setChapter] = useState("");
  const [question, setQuestion] = useState("");
  const [without, setWithout] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [message, setMessage] = useState("");
  const [result, setResult] = useState<AssistantResult | null>(null);
  const [playing, setPlaying] = useState(false);

  const headingRef = useRef<HTMLHeadingElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const audioRef = useRef<{ el: HTMLAudioElement; url: string } | null>(null);

  // A summary / answer produced by voice shows up here too.
  const { lastSummary, lastAnswer } = useStudyState();
  const seen = useRef({ lastSummary, lastAnswer });
  useEffect(() => {
    if (lastSummary && lastSummary !== seen.current.lastSummary) {
      seen.current.lastSummary = lastSummary;
      setResult({
        kind: "summary",
        text: lastSummary.text,
        truncated: lastSummary.truncated,
      });
      setMessage("Summary ready.");
      setStatus("done");
    }
    if (lastAnswer && lastAnswer !== seen.current.lastAnswer) {
      seen.current.lastAnswer = lastAnswer;
      setResult({
        kind: "answer",
        question: lastAnswer.question,
        text: lastAnswer.answer,
        outsideMaterial: !lastAnswer.grounded,
      });
      setMessage("Answer ready.");
      setStatus("done");
    }
  }, [lastSummary, lastAnswer]);

  // Move focus to the result heading once something arrives.
  useEffect(() => {
    if (status === "done" && result) headingRef.current?.focus();
  }, [status, result]);

  const stopAudio = useCallback(() => {
    if (audioRef.current) {
      audioRef.current.el.pause();
      URL.revokeObjectURL(audioRef.current.url);
      audioRef.current = null;
    }
    setPlaying(false);
  }, []);
  useEffect(
    () => () => {
      abortRef.current?.abort();
      stopAudio();
    },
    [stopAudio],
  );

  const input = (): AssistantInput => ({
    fileId: fileId || null,
    withoutDocument: without,
    chapter:
      chapter.trim() && Number(chapter) >= 1
        ? Math.floor(Number(chapter))
        : null,
    question,
    language: voice.language,
  });

  const run = async (
    working: string,
    job: (signal: AbortSignal) => Promise<AssistantResult>,
    ready: string,
  ) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setStatus("loading");
    setMessage(working);
    setResult(null);
    const r = await job(controller.signal);
    if (controller.signal.aborted) return;
    setResult(r);
    setMessage(r.kind === "error" ? "" : ready);
    setStatus("done");
    if (r.kind === "error") voice.speak(r.text);
    else if (
      voice.accessibilityMode &&
      (r.kind === "summary" || r.kind === "answer")
    )
      voice.speak(r.text);
    if (r.kind === "quiz") {
      voice.speak("Quiz ready.");
      navigate(`/classes/${r.classroomId}/quizzes/${r.quizId}`);
    }
    if (r.kind === "audio") {
      stopAudio();
      const url = URL.createObjectURL(r.audio);
      const el = new Audio(url);
      el.onended = stopAudio;
      audioRef.current = { el, url };
      setPlaying(true);
      void el.play().catch(() => stopAudio());
    }
  };

  if (sources.error)
    return <ErrorAlert message={getErrorMessage(sources.error)} />;

  return (
    <DocumentAssistantView
      files={sources.data ?? []}
      fileId={fileId}
      chapter={chapter}
      question={question}
      withoutDocument={without}
      status={sources.isPending ? "loading" : status}
      message={sources.isPending ? "Loading class documents…" : message}
      result={result}
      playing={playing}
      headingRef={headingRef}
      language={voice.language}
      onLanguage={voice.setLanguage}
      onFile={setFileId}
      onChapter={setChapter}
      onQuestion={setQuestion}
      onToggleWithout={setWithout}
      onSummarize={() =>
        void run(
          "Working on it…",
          (s) => actions.summarize(input(), s),
          "Summary ready.",
        )
      }
      onAsk={() =>
        void run(
          "Working on it…",
          (s) => actions.ask(input(), s),
          "Answer ready.",
        )
      }
      onAskByVoice={() => voice.askByVoice()}
      onPlayAnswer={() => {
        if (playing) {
          stopAudio();
          return;
        }
        void run(
          "Getting the audio…",
          (s) => actions.playAnswer(input(), s),
          "Playing the answer.",
        );
      }}
      onGenerateQuiz={() =>
        void run(
          "Making your quiz…",
          (s) => actions.generateQuiz(input(), classroomId, s),
          "Quiz ready.",
        )
      }
    />
  );
}
