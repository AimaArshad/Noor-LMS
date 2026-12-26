/**
 * useSpeak.ts
 * Speak text aloud.
 *
 * Primary:  window.speechSynthesis (SpeechSynthesis API, English).
 * Fallback: POST /api/v1/accessibility/tts → MP3 played with an <audio> element.
 *
 * Long text (answers to questions) is spoken sentence by sentence: Chrome
 * silently stops a single long utterance after ~15 seconds, and the TTS
 * endpoint accepts at most 5000 characters per request.
 *
 * Usage:
 *   const { speak, stop } = useSpeak();
 *   speak("Going to chapter three.");
 */

import { useCallback } from "react";

import { api } from "@/api/client";
import { splitForSpeech } from "@/lib/speechChunks";

// ---------------------------------------------------------------------------
// Internal helpers (module-scoped: one voice for the whole app)
// ---------------------------------------------------------------------------

let _fallbackAudio: HTMLAudioElement | null = null;
let _fallbackUrl: string | null = null;
/** Incremented by every speak()/stop(): stale queues check it and give up. */
let _generation = 0;

function getFallbackAudio(): HTMLAudioElement {
  if (!_fallbackAudio) {
    _fallbackAudio = new Audio();
    _fallbackAudio.setAttribute("aria-hidden", "true");
  }
  return _fallbackAudio;
}

function releaseUrl(): void {
  if (_fallbackUrl) {
    URL.revokeObjectURL(_fallbackUrl);
    _fallbackUrl = null;
  }
}

/** Play one MP3 piece from the server; resolves when it ends (or fails). */
async function playViaTTS(text: string): Promise<void> {
  const { data, headers } = await api.post<Blob>(
    "/accessibility/tts",
    { text },
    { responseType: "blob" },
  );
  const mimeType = (headers["content-type"] as string | undefined) ?? "audio/mpeg";
  releaseUrl();
  _fallbackUrl = URL.createObjectURL(new Blob([data], { type: mimeType }));
  const audio = getFallbackAudio();
  audio.src = _fallbackUrl;
  await new Promise<void>((resolve) => {
    audio.onended = () => resolve();
    audio.onerror = () => resolve();
    audio.play().catch(() => resolve()); // autoplay blocked: give up quietly
  });
}

async function speakViaTTS(text: string, generation: number): Promise<void> {
  for (const piece of splitForSpeech(text, 1000, 300)) {
    if (generation !== _generation) return;
    try {
      await playViaTTS(piece);
    } catch {
      return; // server TTS unavailable: nothing more we can do
    }
  }
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

interface UseSpeakReturn {
  /** Speak `text` using SpeechSynthesis (or TTS fallback). */
  speak: (text: string) => void;
  /** Cancel any ongoing speech immediately. */
  stop: () => void;
}

export function useSpeak(): UseSpeakReturn {
  const stop = useCallback(() => {
    _generation += 1;
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }
    if (_fallbackAudio) {
      _fallbackAudio.pause();
      _fallbackAudio.removeAttribute("src");
    }
    releaseUrl();
  }, []);

  const speak = useCallback(
    (text: string) => {
      if (!text.trim()) return;

      stop(); // cancel any previous utterance
      const generation = _generation;

      // --- Primary: Web Speech API, one sentence group at a time ---
      if (typeof window !== "undefined" && window.speechSynthesis) {
        const pieces = splitForSpeech(text, 220);
        const speakPiece = (i: number) => {
          if (generation !== _generation || i >= pieces.length) return;
          const utterance = new SpeechSynthesisUtterance(pieces[i]);
          utterance.lang = "en-US";
          utterance.rate = 1;
          utterance.onend = () => speakPiece(i + 1);
          utterance.onerror = (event) => {
            // stop()/cancel() raises 'canceled'/'interrupted': that is not a failure,
            // so do not replay the old text through the server voice (double voice).
            const err = (event as SpeechSynthesisErrorEvent).error;
            if (err === "canceled" || err === "interrupted") return;
            if (generation !== _generation) return;
            void speakViaTTS(pieces.slice(i).join(" "), generation);
          };
          window.speechSynthesis.speak(utterance);
        };
        speakPiece(0);
        return;
      }

      // --- Fallback: server-side TTS ---
      void speakViaTTS(text, generation);
    },
    [stop],
  );

  return { speak, stop };
}
