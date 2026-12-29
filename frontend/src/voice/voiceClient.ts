/**
 * voiceClient.ts
 * HTTP helpers for the voice command and transcription endpoints.
 * Uses the shared `api` Axios instance (auth + refresh interceptors included).
 */

import { api } from "@/api/client";

// ---------------------------------------------------------------------------
// Types — mirroring backend/app/schemas/voice.py exactly
// ---------------------------------------------------------------------------

export interface VoiceTarget {
  audiobook_id: string | null;
  section_seq: number | null;
  segment_seq: number | null;
  page: number | null;
  /** Document the command refers to (study assistant). */
  file_id?: string | null;
  /** For "summarize": "document" | "chapter" | "current". */
  scope?: string | null;
}

export interface VoiceSource {
  file_id: string;
  file_name: string;
  chunk_index: number;
  snippet: string;
}

export interface VoiceCommandResponse {
  intent: string;
  action: string;
  target: VoiceTarget;
  speech: string;
  /** Text reply (e.g. "What is your question?"). */
  reply_text?: string | null;
  /** Summary mode for action "summarize_file": "brief" | "detailed" | "exam". */
  mode?: string | null;
  grounded?: boolean | null;
  sources?: VoiceSource[];
  /** What to do with the action (file_id, chapter, question, num_questions, ...). */
  params?: Record<string, unknown>;
  /** Reserved: spoken reply from the server (always null for now). */
  audio_url?: string | null;
  /** "en" | "ur" */
  language?: string;
  /** For intent "ask": the question to send to POST /audiobooks/{id}/ask. */
  question?: string | null;
}

export interface TranscribeResponse {
  text: string;
  language: string;
}

// ---------------------------------------------------------------------------
// API calls
// ---------------------------------------------------------------------------

/**
 * POST /api/v1/voice/command
 *
 * @param text        Voice transcript text (1–2000 chars).
 * @param audiobookId Optional UUID string to pin the target audiobook.
 * @param fileId      Optional document being studied (questions are answered from it).
 */
export async function sendCommand(
  text: string,
  audiobookId?: string,
  fileId?: string,
  language: "en" | "ur" = "en",
): Promise<VoiceCommandResponse> {
  const body: Record<string, unknown> = { text, audiobook_id: audiobookId ?? null };
  if (language !== "en") body.language = language; // "en" is the server default
  if (fileId) body.file_id = fileId;
  // A spoken question is answered by the AI, which can take a while.
  const { data } = await api.post<VoiceCommandResponse>("/voice/command", body, { timeout: 240_000 });
  return data;
}

/**
 * POST /api/v1/voice/transcribe
 *
 * Sends the audio Blob as multipart/form-data with the field name "audio".
 *
 * @param blob     Audio blob (WAV, WebM, MP3, OGG — max 10 MB).
 * @param filename Optional filename hint (defaults to "recording.webm").
 */
export async function transcribeBlob(
  blob: Blob,
  filename = "recording.webm",
): Promise<TranscribeResponse> {
  const form = new FormData();
  form.append("audio", blob, filename);
  const { data } = await api.post<TranscribeResponse>("/voice/transcribe", form, {
    headers: { "Content-Type": "multipart/form-data" },
    // TTS + Whisper can be slow on first call; give it extra time.
    timeout: 60_000,
  });
  return data;
}

