import type { SummaryMode } from "@/features/study/api";
import type { VoiceCommandResponse } from "@/voice/voiceClient";

export interface StudyChapter {
  id: string;
  seq: number;
  title: string;
}

/** A summary to create right away (from a voice command). */
export interface SummaryRequest {
  mode: SummaryMode;
  sectionId: string | null;
  nonce: number;
}

export const SUMMARY_MODES: SummaryMode[] = ["brief", "detailed", "exam"];

/** Translate a backend "summarize" voice command into a request for the study panel. */
export function requestFromCommand(
  cmd: VoiceCommandResponse,
  chapters: StudyChapter[],
  currentChapterId: string | null,
  nonce = Date.now(),
): SummaryRequest {
  const mode = (SUMMARY_MODES as string[]).includes(cmd.mode ?? "") ? (cmd.mode as SummaryMode) : "brief";
  let sectionId: string | null = null;
  if (cmd.target?.scope === "chapter" && cmd.target.section_seq != null) {
    sectionId = chapters.find((c) => c.seq === cmd.target.section_seq)?.id ?? null;
  } else if (cmd.target?.scope === "current") {
    sectionId = currentChapterId;
  }
  return { mode, sectionId, nonce };
}
