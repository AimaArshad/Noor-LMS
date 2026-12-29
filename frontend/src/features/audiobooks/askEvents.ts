/** Voice Q&A stream events and pure helpers (no network, unit-testable). */

export interface AskSourcesEvent {
  type: "sources";
  route: "pages" | "first" | "search";
  pages: string[];
}
export interface AskSentenceEvent {
  type: "sentence";
  kind: "text" | "code";
  text: string;
  /** base64 MP3 of this sentence ("" if speech failed). */
  audio: string;
}
export interface AskDoneEvent {
  type: "done";
  answer: string;
}
export interface AskErrorEvent {
  type: "error";
  message: string;
}
export type AskEvent = AskSourcesEvent | AskSentenceEvent | AskDoneEvent | AskErrorEvent;

/** Split NDJSON text into complete lines; returns [events, rest]. */
export function parseNdjson(buffer: string): [AskEvent[], string] {
  const lines = buffer.split("\n");
  const rest = lines.pop() ?? "";
  const events: AskEvent[] = [];
  for (const line of lines) {
    if (!line.trim()) continue;
    try {
      events.push(JSON.parse(line) as AskEvent);
    } catch {
      /* ignore a garbled line */
    }
  }
  return [events, rest];
}

export function base64ToBlob(b64: string, type = "audio/mpeg"): Blob {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type });
}
