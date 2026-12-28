/**
 * Study assistant UI (NotebookLM-style) for one document:
 *  - SummaryCard: short / detailed / exam-notes summaries of the whole document
 *    or one chapter, read aloud with the Piper voice.
 *  - AskCard: questions answered from the document (or, clearly labelled, from
 *    general knowledge), typed or spoken.
 *
 * Voice: "summarize this chapter", "exam notes for chapter two", or any spoken
 * question ("what is photosynthesis") work while this panel is on screen.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpenText, MessageCircleQuestion, Mic, Pause, Play, SkipBack, SkipForward, Square } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { getErrorMessage } from "@/api/errors";
import { ErrorAlert } from "@/components/common/ErrorAlert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { MODE_LABELS, studyApi, type AnswerSource, type SummaryMode } from "@/features/study/api";
import { useReadAloud, type ReadAloud } from "@/features/study/useReadAloud";
import { cn } from "@/lib/utils";
import { useVoice } from "@/voice/VoiceProvider";
import {
  requestFromCommand,
  SUMMARY_MODES as MODES,
  type StudyChapter,
  type SummaryRequest,
} from "@/features/study/summaryRequest";
import type { VoiceCommandResponse } from "@/voice/voiceClient";

export type { StudyChapter } from "@/features/study/summaryRequest";

// ---------------------------------------------------------------------------
// Read-aloud controls
// ---------------------------------------------------------------------------

function ReadAloudControls({ reader, label }: { reader: ReadAloud; label: string }) {
  const active = reader.status === "playing" || reader.status === "loading";
  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label={`${label} controls`}>
      <Button type="button" variant="outline" size="sm" onClick={reader.previous} disabled={reader.total === 0} aria-label="Previous part">
        <SkipBack aria-hidden="true" />
      </Button>
      <Button type="button" size="sm" onClick={reader.toggle} disabled={reader.total === 0} className="min-w-24">
        {active ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
        {active ? "Pause" : reader.status === "paused" ? "Resume" : "Listen"}
      </Button>
      <Button type="button" variant="outline" size="sm" onClick={reader.next} disabled={reader.total === 0} aria-label="Next part">
        <SkipForward aria-hidden="true" />
      </Button>
      <Button type="button" variant="ghost" size="sm" onClick={reader.stop} disabled={reader.status === "idle"} aria-label="Stop reading">
        <Square aria-hidden="true" />
      </Button>
      <Button type="button" variant="ghost" size="sm" onClick={() => reader.changeRate(-1)} aria-label="Read slower">
        Slower
      </Button>
      <span className="min-w-10 text-center text-sm tabular-nums" aria-label={`Reading speed ${reader.rate} times`}>
        {reader.rate}x
      </span>
      <Button type="button" variant="ghost" size="sm" onClick={() => reader.changeRate(1)} aria-label="Read faster">
        Faster
      </Button>
      {reader.total > 0 ? (
        <span className="text-xs text-muted-foreground">
          Part {Math.min(reader.index + 1, reader.total)} of {reader.total}
        </span>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Summary
// ---------------------------------------------------------------------------

interface SummaryCardProps {
  fileId: string;
  title: string;
  chapters?: StudyChapter[];
  currentChapterId?: string | null;
  request?: SummaryRequest | null;
  reader: ReadAloud;
  onBeforeRead?: () => void;
}

export function SummaryCard({
  fileId,
  title,
  chapters = [],
  currentChapterId = null,
  request,
  reader,
  onBeforeRead,
}: SummaryCardProps) {
  const queryClient = useQueryClient();
  const { stopSpeaking } = useVoice();
  const [mode, setMode] = useState<SummaryMode>("brief");
  const [sectionId, setSectionId] = useState<string | null>(null);
  const autoReadRef = useRef(false);
  const scopeId = useId();

  const key = ["study", "summary", fileId, mode, sectionId ?? "document"] as const;
  const summary = useQuery({
    queryKey: key,
    queryFn: () => studyApi.getSummary(fileId, mode, sectionId),
    refetchInterval: (q) => (q.state.data?.status === "pending" ? 3000 : false),
  });

  const create = useMutation({
    mutationFn: (vars: { mode: SummaryMode; sectionId: string | null; refresh?: boolean }) =>
      studyApi.requestSummary(fileId, { mode: vars.mode, section_id: vars.sectionId, refresh: vars.refresh }),
    onSuccess: (data, vars) => {
      queryClient.setQueryData(["study", "summary", fileId, vars.mode, vars.sectionId ?? "document"], data);
    },
  });

  const read = useCallback(
    (text: string) => {
      stopSpeaking();
      onBeforeRead?.();
      reader.start(text);
    },
    [reader, onBeforeRead, stopSpeaking],
  );

  const run = useCallback(
    (m: SummaryMode, sid: string | null, opts: { refresh?: boolean; autoRead?: boolean } = {}) => {
      setMode(m);
      setSectionId(sid);
      autoReadRef.current = opts.autoRead ?? true;
      create.mutate({ mode: m, sectionId: sid, refresh: opts.refresh });
    },
    [create],
  );

  // A voice command asked for a summary.
  const lastNonce = useRef<number | null>(null);
  useEffect(() => {
    if (request && request.nonce !== lastNonce.current) {
      lastNonce.current = request.nonce;
      run(request.mode, request.sectionId, { autoRead: true });
    }
  }, [request, run]);

  // Ready → read it aloud when it was requested.
  const data = summary.data;
  useEffect(() => {
    if (!data || data.status === "pending") return;
    if (autoReadRef.current && data.status === "ready" && data.content) read(data.content);
    autoReadRef.current = false;
  }, [data, read]);

  const pending = create.isPending || data?.status === "pending";
  const error = create.error
    ? getErrorMessage(create.error)
    : data?.status === "failed"
      ? data.error === "extraction unavailable"
        ? "The text of this document could not be read, so it cannot be summarized."
        : (data.error ?? "The summary could not be created.")
      : null;
  const scopeLabel = sectionId ? (chapters.find((c) => c.id === sectionId)?.title ?? "Chapter") : title;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <BookOpenText className="h-5 w-5" aria-hidden="true" />
          Summary
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {chapters.length > 0 ? (
          <div className="space-y-1">
            <label htmlFor={scopeId} className="text-sm font-medium">
              What to summarize
            </label>
            <select
              id={scopeId}
              className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              value={sectionId ?? ""}
              onChange={(e) => setSectionId(e.target.value || null)}
            >
              <option value="">Whole document</option>
              {currentChapterId ? <option value={currentChapterId}>Current chapter</option> : null}
              {chapters.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title}
                </option>
              ))}
            </select>
          </div>
        ) : null}

        <div className="flex flex-wrap gap-2" role="group" aria-label="Summary type">
          {MODES.map((m) => (
            <Button
              key={m}
              type="button"
              variant={m === mode ? "default" : "outline"}
              aria-pressed={m === mode}
              disabled={pending}
              onClick={() => run(m, sectionId)}
            >
              {MODE_LABELS[m]}
            </Button>
          ))}
        </div>

        <p role="status" aria-live="polite" className="min-h-5 text-sm text-muted-foreground">
          {pending
            ? "Preparing the summary. This can take up to a minute for long documents."
            : data?.status === "ready"
              ? "Summary ready."
              : ""}
        </p>
        <ErrorAlert message={error} />

        {data?.status === "ready" && data.content ? (
          <div className="space-y-3">
            <ReadAloudControls reader={reader} label="Summary" />
            <article
              aria-label={`${MODE_LABELS[data.mode] ?? "Summary"} of ${scopeLabel}`}
              className="max-h-[28rem] space-y-3 overflow-y-auto rounded-md border bg-muted/30 p-4 text-sm leading-relaxed"
            >
              {data.content.split(/\n{2,}/).map((para, i) => (
                <p key={i} className="whitespace-pre-line">
                  {para}
                </p>
              ))}
            </article>
            <Button type="button" variant="link" size="sm" className="px-0" onClick={() => run(mode, sectionId, { refresh: true })}>
              Create a new version
            </Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Questions
// ---------------------------------------------------------------------------

interface Turn {
  id: number;
  question: string;
  answer: string;
  grounded: boolean;
  sources: AnswerSource[];
}

interface AskCardProps {
  fileIds?: string[];
  classroomId?: string | null;
  /** Shown in the intro text: what the answers are based on. */
  scopeLabel: string;
  onBeforeRead?: () => void;
}

export function AskCard({ fileIds = [], classroomId = null, scopeLabel, onBeforeRead }: AskCardProps) {
  const { speak, accessibilityMode, listen, listening, onCommand } = useVoice();
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const inputId = useId();
  const counter = useRef(0);

  const add = useCallback((t: Omit<Turn, "id">) => {
    counter.current += 1;
    setTurns((prev) => [...prev, { ...t, id: counter.current }]);
  }, []);

  const ask = useMutation({
    mutationFn: (q: string) =>
      studyApi.ask({
        question: q,
        file_ids: fileIds,
        classroom_id: fileIds.length ? null : classroomId,
        history: turns.slice(-3).map((t) => ({ question: t.question, answer: t.answer.slice(0, 6000) })),
      }),
    onSuccess: (res, q) => {
      add({ question: q, answer: res.answer, grounded: res.grounded, sources: res.sources });
      if (accessibilityMode) {
        onBeforeRead?.();
        speak(res.answer);
      }
    },
  });

  // A spoken question: the voice endpoint only parses it; this panel asks the study API
  // (and reads the answer aloud in accessibility mode).
  const askRef = useRef(ask.mutate);
  useEffect(() => {
    askRef.current = ask.mutate;
  });
  useEffect(
    () =>
      onCommand((cmd) => {
        const q = cmd.action === "ask_question" ? cmd.params?.question : null;
        if (typeof q === "string" && q.trim()) askRef.current(q.trim());
      }),
    [onCommand],
  );

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const q = question.trim();
    if (!q || ask.isPending) return;
    setQuestion("");
    ask.mutate(q);
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <MessageCircleQuestion className="h-5 w-5" aria-hidden="true" />
          Ask a question
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Answers come from {scopeLabel}. If the answer is not there, you get a general answer that says it is
          outside the provided material. You can also press V and ask out loud.
        </p>

        <form onSubmit={submit} className="space-y-2">
          <label htmlFor={inputId} className="text-sm font-medium">
            Your question
          </label>
          <textarea
            id={inputId}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) submit(e);
            }}
            rows={2}
            maxLength={2000}
            placeholder="For example: What is photosynthesis?"
            className="w-full rounded-md border border-input bg-background p-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={!question.trim() || ask.isPending}>
              {ask.isPending ? "Thinking…" : "Ask"}
            </Button>
            <Button type="button" variant="outline" onClick={listen} aria-pressed={listening}>
              <Mic aria-hidden="true" />
              {listening ? "Listening…" : "Ask by voice"}
            </Button>
          </div>
        </form>
        <ErrorAlert message={ask.error ? getErrorMessage(ask.error) : null} />

        {turns.length > 0 ? (
          <ol role="log" aria-live="polite" aria-label="Questions and answers" className="space-y-3">
            {turns.map((t) => (
              <li key={t.id} className="space-y-2 rounded-md border p-3">
                <p className="text-sm font-medium">Q: {t.question}</p>
                <p className="whitespace-pre-line text-sm leading-relaxed">{t.answer}</p>
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span
                    className={cn(
                      "rounded-full px-2 py-0.5",
                      t.grounded ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground",
                    )}
                  >
                    {t.grounded ? "From your class material" : "General knowledge"}
                  </span>
                  {t.sources.length > 0 ? (
                    <span>Source: {[...new Set(t.sources.map((s) => s.file_name))].join(", ")}</span>
                  ) : null}
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      onBeforeRead?.();
                      speak(t.answer);
                    }}
                    aria-label="Read this answer aloud"
                  >
                    <Play aria-hidden="true" />
                    Listen
                  </Button>
                </div>
              </li>
            ))}
          </ol>
        ) : null}
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Panel for one document
// ---------------------------------------------------------------------------

interface StudyPanelProps {
  fileId: string;
  title: string;
  chapters?: StudyChapter[];
  currentChapterId?: string | null;
  /** A "summarize" voice command that opened this page. */
  pendingCommand?: VoiceCommandResponse | null;
  /** Called before anything is read aloud (e.g. pause the audiobook). */
  onBeforeRead?: () => void;
}

export function StudyPanel({
  fileId,
  title,
  chapters = [],
  currentChapterId = null,
  pendingCommand = null,
  onBeforeRead,
}: StudyPanelProps) {
  const { setActiveFile, onCommand } = useVoice();
  const reader = useReadAloud();
  const [request, setRequest] = useState<SummaryRequest | null>(null);

  // Spoken questions now refer to this document.
  useEffect(() => {
    setActiveFile(fileId);
    return () => setActiveFile(null);
  }, [fileId, setActiveFile]);

  // Keep the latest values for the voice handler without re-subscribing.
  const ctxRef = useRef({ chapters, currentChapterId });
  useEffect(() => {
    ctxRef.current = { chapters, currentChapterId };
  }, [chapters, currentChapterId]);

  const handled = useRef<VoiceCommandResponse | null>(null);
  useEffect(() => {
    if (pendingCommand && pendingCommand !== handled.current && pendingCommand.action === "summarize_file") {
      handled.current = pendingCommand;
      setRequest(requestFromCommand(pendingCommand, chapters, currentChapterId));
    }
  }, [pendingCommand, chapters, currentChapterId]);

  const { pause: pauseReading, status: readingStatus } = reader;
  const readingRef = useRef(readingStatus);
  useEffect(() => {
    readingRef.current = readingStatus;
  }, [readingStatus]);

  useEffect(
    () =>
      onCommand((cmd) => {
        if (cmd.action === "summarize_file" && (!cmd.target?.file_id || cmd.target.file_id === fileId)) {
          setRequest(requestFromCommand(cmd, ctxRef.current.chapters, ctxRef.current.currentChapterId));
        } else if (["pause", "stop", "stop_speech"].includes(cmd.action) && readingRef.current !== "idle") {
          pauseReading();
        }
      }),
    [onCommand, fileId, pauseReading],
  );

  return (
    <section aria-label="Study assistant" className="space-y-4">
      <h2 className="text-lg font-semibold">Study assistant</h2>
      <SummaryCard
        fileId={fileId}
        title={title}
        chapters={chapters}
        currentChapterId={currentChapterId}
        request={request}
        reader={reader}
        onBeforeRead={onBeforeRead}
      />
      <AskCard fileIds={[fileId]} scopeLabel={`“${title}”`} onBeforeRead={onBeforeRead} />
    </section>
  );
}
