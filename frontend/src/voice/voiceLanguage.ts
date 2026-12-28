/**
 * Voice language ("en" | "ur"), remembered in localStorage.
 *
 * It selects the recognizer language (en-US / ur-PK) and is sent to /voice/command so the
 * backend understands Urdu phrases. Replies stay English until Urdu speech is added.
 */
import { useSyncExternalStore } from "react";

export type VoiceLanguage = "en" | "ur";

const KEY = "noor.voiceLanguage";
const listeners = new Set<() => void>();

export function getVoiceLanguage(): VoiceLanguage {
  try {
    return localStorage.getItem(KEY) === "ur" ? "ur" : "en";
  } catch {
    return "en";
  }
}

export function setVoiceLanguage(lang: VoiceLanguage): void {
  try {
    localStorage.setItem(KEY, lang);
  } catch {
    /* private mode: keep going without persistence */
  }
  listeners.forEach((l) => l());
}

export function useVoiceLanguage(): VoiceLanguage {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    getVoiceLanguage,
    () => "en",
  );
}

/** Recognizer language tag for the Web Speech API. */
export const recognitionLang = (lang: VoiceLanguage): string =>
  lang === "ur" ? "ur-PK" : "en-US";

/** "switch to Urdu" / "اردو" ... -> the language to switch to, else null. */
export function detectLanguageSwitch(text: string): VoiceLanguage | null {
  const t = text
    .trim()
    .toLowerCase()
    .replace(/[.!?،؟]+$/, "");
  if (
    /^(?:please\s+)?(?:switch|change|go)\s+to\s+urdu$|^(?:speak|use)\s+urdu$|^urdu\s+(?:mein|me)\s+bolo$|^اردو(?:\s+میں\s+بولو)?$/.test(
      t,
    )
  ) {
    return "ur";
  }
  if (
    /^(?:please\s+)?(?:switch|change|go)\s+to\s+english$|^(?:speak|use)\s+english$|^english\s+(?:mein|me)\s+bolo$|^انگریزی(?:\s+میں\s+بولو)?$/.test(
      t,
    )
  ) {
    return "en";
  }
  return null;
}
