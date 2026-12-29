/**
 * Voice Q&A: POST /audiobooks/{id}/ask streams NDJSON events.
 *
 * Axios cannot read a response while it is still arriving, so this uses fetch
 * with the same access token (and one token refresh on 401).
 */
import { refreshAccessToken } from "@/api/client";
import { env } from "@/lib/env";
import { useAuthStore } from "@/store/auth";

import { parseNdjson, type AskEvent } from "./askEvents";

export type { AskEvent } from "./askEvents";

async function post(audiobookId: string, question: string, token: string | null, signal: AbortSignal) {
  return fetch(`${env.API_URL}/audiobooks/${audiobookId}/ask`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/x-ndjson",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ question }),
    signal,
  });
}

/** Ask a question; `onEvent` is called for each event as it arrives. */
export async function askQuestion(
  audiobookId: string,
  question: string,
  onEvent: (e: AskEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  let res = await post(audiobookId, question, useAuthStore.getState().accessToken, signal);
  if (res.status === 401) {
    const token = await refreshAccessToken();
    res = await post(audiobookId, question, token, signal);
  }
  if (!res.ok || !res.body) throw new Error(`Question failed (${res.status})`);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const [events, rest] = parseNdjson(buffer);
    buffer = rest;
    events.forEach(onEvent);
  }
  const [events] = parseNdjson(buffer + "\n");
  events.forEach(onEvent);
}
