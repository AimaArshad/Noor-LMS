/**
 * Latest study results, shared by the voice handler and the assistant panel so a summary
 * or answer asked by voice also shows up on screen (and "read the summary" can replay it).
 */
import { useSyncExternalStore } from "react";

export interface LastSummary {
  fileId: string | null;
  text: string;
  truncated: boolean;
}
export interface LastAnswer {
  question: string;
  answer: string;
  /** False = "outside the provided material". */
  grounded: boolean;
}
export interface StudyState {
  lastSummary: LastSummary | null;
  lastAnswer: LastAnswer | null;
}

let state: StudyState = { lastSummary: null, lastAnswer: null };
const listeners = new Set<() => void>();

export const studyStore = {
  get: (): StudyState => state,
  set(patch: Partial<StudyState>): void {
    state = { ...state, ...patch };
    listeners.forEach((l) => l());
  },
  reset(): void {
    state = { lastSummary: null, lastAnswer: null };
    listeners.forEach((l) => l());
  },
  subscribe(cb: () => void): () => void {
    listeners.add(cb);
    return () => listeners.delete(cb);
  },
};

export function useStudyState(): StudyState {
  return useSyncExternalStore(
    studyStore.subscribe,
    studyStore.get,
    studyStore.get,
  );
}
