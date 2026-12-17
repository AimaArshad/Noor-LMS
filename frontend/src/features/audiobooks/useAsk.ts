/**
 * useAsk — ask a question about the open book and play the spoken answer.
 *
 * Sentences arrive one by one (each with its own MP3) and are played in order
 * on a separate <audio> element, so the first sentence is heard while the
 * rest of the answer is still being written. The book's own audio stays
 * paused until the answer ends.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { askQuestion } from "./askApi";
import { base64ToBlob, type AskEvent } from "./askEvents";

export type AskStatus = "idle" | "thinking" | "speaking" | "done" | "error";

export interface AnswerState {
  question: string;
  status: AskStatus;
  pages: string[];
  parts: { kind: "text" | "code"; text: string }[];
  error: string | null;
}

const EMPTY: AnswerState = { question: "", status: "idle", pages: [], parts: [], error: null };

export function useAsk(audiobookId: string) {
  const [answer, setAnswer] = useState<AnswerState>(EMPTY);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const queueRef = useRef<string[]>([]);
  const playingRef = useRef(false);
  const streamDoneRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const finishRef = useRef<(() => void) | null>(null);

  const cleanupQueue = () => {
    queueRef.current.forEach((u) => URL.revokeObjectURL(u));
    queueRef.current = [];
  };

  const maybeFinish = useCallback(() => {
    if (streamDoneRef.current && !playingRef.current && queueRef.current.length === 0) {
      setAnswer((a) => (a.status === "error" ? a : { ...a, status: "done" }));
      const fn = finishRef.current;
      finishRef.current = null;
      fn?.();
    }
  }, []);

  const playNext = useCallback(() => {
    // A loop instead of recursion: skip sentences whose audio will not play.
    const step = (): void => {
      const audio = audioRef.current;
      const url = queueRef.current.shift();
      if (!audio || !url) {
        playingRef.current = false;
        maybeFinish();
        return;
      }
      playingRef.current = true;
      audio.src = url;
      audio.play().catch(() => {
        URL.revokeObjectURL(url);
        step();
      });
    };
    step();
  }, [maybeFinish]);

  useEffect(() => {
    const audio = new Audio();
    audioRef.current = audio;
    const onEnded = () => {
      if (audio.src.startsWith("blob:")) URL.revokeObjectURL(audio.src);
      playNext();
    };
    audio.addEventListener("ended", onEnded);
    return () => {
      audio.removeEventListener("ended", onEnded);
      audio.pause();
      abortRef.current?.abort();
      cleanupQueue();
    };
  }, [playNext]);

  /** Stop the answer now (new question, mic opened, leaving the page). */
  const stop = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    finishRef.current = null;
    audioRef.current?.pause();
    playingRef.current = false;
    cleanupQueue();
  }, []);

  /** Ask; `onFinished` runs after the last sentence has been spoken. */
  const ask = useCallback(
    (question: string, onFinished?: () => void) => {
      stop();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      finishRef.current = onFinished ?? null;
      streamDoneRef.current = false;
      setAnswer({ ...EMPTY, question, status: "thinking" });

      const onEvent = (e: AskEvent) => {
        if (ctrl.signal.aborted) return;
        if (e.type === "sources") {
          setAnswer((a) => ({ ...a, pages: e.pages }));
        } else if (e.type === "sentence") {
          setAnswer((a) => ({ ...a, status: "speaking", parts: [...a.parts, { kind: e.kind, text: e.text }] }));
          if (e.audio) {
            queueRef.current.push(URL.createObjectURL(base64ToBlob(e.audio)));
            if (!playingRef.current) playNext();
          }
        } else if (e.type === "error") {
          setAnswer((a) => ({ ...a, status: "error", error: e.message }));
        }
      };

      askQuestion(audiobookId, question, onEvent, ctrl.signal)
        .catch((err: unknown) => {
          if (ctrl.signal.aborted) return;
          setAnswer((a) => ({
            ...a,
            status: "error",
            error: err instanceof Error ? err.message : "The question could not be answered.",
          }));
        })
        .finally(() => {
          if (ctrl.signal.aborted) return;
          streamDoneRef.current = true;
          maybeFinish();
        });
    },
    [audiobookId, maybeFinish, playNext, stop],
  );

  return { answer, ask, stop };
}
