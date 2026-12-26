/**
 * Read a long text (a summary) aloud with the server's Piper voice, like a
 * short audiobook: chunked requests to POST /accessibility/tts, the next
 * chunk prefetched while the current one plays. Falls back to the browser
 * voice for a chunk when server TTS fails.
 *
 * Controls: play/pause, next/previous part, speed (applied client-side).
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "@/api/client";
import { splitForSpeech } from "@/lib/speechChunks";

export type ReadAloudStatus = "idle" | "loading" | "playing" | "paused";

export const READ_RATES = [0.75, 1, 1.25, 1.5, 1.75, 2] as const;

export interface ReadAloud {
  status: ReadAloudStatus;
  /** 0-based part being read, and the number of parts. */
  index: number;
  total: number;
  rate: number;
  start: (text: string, fromIndex?: number) => void;
  toggle: () => void;
  pause: () => void;
  stop: () => void;
  next: () => void;
  previous: () => void;
  changeRate: (dir: 1 | -1) => void;
}

export function useReadAloud(): ReadAloud {
  const [status, setStatus] = useState<ReadAloudStatus>("idle");
  const [index, setIndex] = useState(0);
  const [rate, setRate] = useState(1);
  const [chunks, setChunks] = useState<string[]>([]);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const urlCache = useRef(new Map<string, Promise<string>>());
  const chunksRef = useRef<string[]>([]);
  const indexRef = useRef(0);
  const rateRef = useRef(1);
  const runRef = useRef(0); // increments on every start/stop/jump: stale callbacks give up

  const audio = () => {
    if (!audioRef.current) {
      audioRef.current = new Audio();
      audioRef.current.setAttribute("aria-hidden", "true");
    }
    return audioRef.current;
  };

  const fetchUrl = useCallback((text: string) => {
    let p = urlCache.current.get(text);
    if (!p) {
      p = api
        .post<Blob>("/accessibility/tts", { text }, { responseType: "blob", timeout: 60_000 })
        .then((r) => URL.createObjectURL(new Blob([r.data], { type: "audio/mpeg" })));
      p.catch(() => urlCache.current.delete(text));
      urlCache.current.set(text, p);
    }
    return p;
  }, []);

  const clearCache = useCallback(() => {
    for (const p of urlCache.current.values()) {
      void p.then((u) => URL.revokeObjectURL(u)).catch(() => undefined);
    }
    urlCache.current.clear();
  }, []);

  const halt = useCallback(() => {
    runRef.current += 1;
    if (audioRef.current) {
      audioRef.current.onended = null;
      audioRef.current.pause();
    }
    if (typeof window !== "undefined" && window.speechSynthesis) window.speechSynthesis.cancel();
  }, []);

  const playFromRef = useRef<(i: number) => void>(() => undefined);
  const playFrom = useCallback(
    (i: number) => {
      halt();
      const run = runRef.current;
      const list = chunksRef.current;
      if (i < 0 || i >= list.length) {
        setStatus("idle");
        return;
      }
      indexRef.current = i;
      setIndex(i);
      setStatus("loading");

      const advance = () => {
        if (run === runRef.current) playFromRef.current(i + 1);
      };

      fetchUrl(list[i])
        .then((url) => {
          if (run !== runRef.current) return;
          if (i + 1 < list.length) void fetchUrl(list[i + 1]).catch(() => undefined); // prefetch
          const el = audio();
          el.src = url;
          el.playbackRate = rateRef.current;
          el.onended = advance;
          return el.play().then(() => {
            if (run === runRef.current) setStatus("playing");
          });
        })
        .catch(() => {
          if (run !== runRef.current) return;
          // Server voice unavailable: read this part with the browser voice.
          if (typeof window !== "undefined" && window.speechSynthesis) {
            const u = new SpeechSynthesisUtterance(list[i]);
            u.lang = "en-US";
            u.rate = rateRef.current;
            u.onend = advance;
            window.speechSynthesis.speak(u);
            setStatus("playing");
          } else {
            setStatus("idle");
          }
        });
    },
    [fetchUrl, halt],
  );
  useEffect(() => {
    playFromRef.current = playFrom;
  }, [playFrom]);

  const start = useCallback(
    (text: string, fromIndex = 0) => {
      const list = splitForSpeech(text, 700, 250);
      if (chunksRef.current.join("\n") !== list.join("\n")) clearCache();
      chunksRef.current = list;
      setChunks(list);
      playFrom(Math.min(Math.max(0, fromIndex), list.length - 1));
    },
    [clearCache, playFrom],
  );

  const pause = useCallback(() => {
    if (audioRef.current && !audioRef.current.paused) {
      audioRef.current.pause();
      setStatus("paused");
      return;
    }
    // Browser-voice fallback cannot resume mid-sentence: restart the part later.
    halt();
    setStatus((s) => (s === "idle" ? s : "paused"));
  }, [halt]);

  const toggle = useCallback(() => {
    if (status === "playing" || status === "loading") {
      pause();
      return;
    }
    const el = audioRef.current;
    if (status === "paused" && el && el.src && el.onended) {
      void el.play().then(() => setStatus("playing"));
      return;
    }
    if (chunksRef.current.length) playFrom(status === "paused" ? indexRef.current : 0);
  }, [status, pause, playFrom]);

  const stop = useCallback(() => {
    halt();
    setStatus("idle");
  }, [halt]);

  const next = useCallback(() => playFrom(indexRef.current + 1), [playFrom]);
  const previous = useCallback(() => playFrom(Math.max(0, indexRef.current - 1)), [playFrom]);

  const changeRate = useCallback((dir: 1 | -1) => {
    const pos = READ_RATES.indexOf(rateRef.current as (typeof READ_RATES)[number]);
    const nextRate = READ_RATES[Math.min(READ_RATES.length - 1, Math.max(0, (pos < 0 ? 1 : pos) + dir))];
    rateRef.current = nextRate;
    setRate(nextRate);
    if (audioRef.current) audioRef.current.playbackRate = nextRate;
  }, []);

  // Release audio and object URLs on unmount.
  useEffect(
    () => () => {
      halt();
      clearCache();
    },
    [halt, clearCache],
  );

  return { status, index, total: chunks.length, rate, start, toggle, pause, stop, next, previous, changeRate };
}
