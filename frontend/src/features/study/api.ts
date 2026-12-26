import { api } from "@/api/client";
import { getStatus } from "@/api/errors";

// Mirrors backend/app/schemas/study.py

export type SummaryMode = "brief" | "detailed" | "exam";
export type SummaryStatus = "pending" | "ready" | "failed";

export interface Summary {
  id: string;
  file_id: string;
  scope: string;
  mode: SummaryMode;
  status: SummaryStatus;
  title: string | null;
  content: string | null;
  provider: string | null;
  error: string | null;
  updated_at: string;
}

export interface AnswerSource {
  file_id: string;
  file_name: string;
  chunk_index: number;
  snippet: string;
}

export interface AskResponse {
  answer: string;
  grounded: boolean;
  sources: AnswerSource[];
  provider: string | null;
}

export interface HistoryTurn {
  question: string;
  answer: string;
}

export interface StudySource {
  file_id: string;
  name: string;
  mime_type: string;
  origin: "material" | "assignment" | "audiobook";
  title: string;
  audiobook_id: string | null;
}

export const MODE_LABELS: Record<SummaryMode, string> = {
  brief: "Short summary",
  detailed: "Detailed summary",
  exam: "Exam notes",
};

/** AI calls can be slow (free tiers, long documents). */
const AI_TIMEOUT = 240_000;

export const studyApi = {
  sources: (classroomId: string) =>
    api.get<StudySource[]>(`/study/classrooms/${classroomId}/sources`).then((r) => r.data),

  /** Returns the cached summary, or a pending one that is being generated. */
  requestSummary: (
    fileId: string,
    body: { mode: SummaryMode; section_id?: string | null; refresh?: boolean },
  ) =>
    api
      .post<Summary>(`/study/files/${fileId}/summary`, body, { timeout: AI_TIMEOUT })
      .then((r) => r.data),

  /** null when no summary exists yet. */
  getSummary: async (fileId: string, mode: SummaryMode, sectionId?: string | null) => {
    try {
      const r = await api.get<Summary>(`/study/files/${fileId}/summary`, {
        params: { mode, ...(sectionId ? { section_id: sectionId } : {}) },
      });
      return r.data;
    } catch (err) {
      if (getStatus(err) === 404) return null;
      throw err;
    }
  },

  ask: (body: {
    question: string;
    file_ids?: string[];
    classroom_id?: string | null;
    history?: HistoryTurn[];
  }) => api.post<AskResponse>("/study/ask", body, { timeout: AI_TIMEOUT }).then((r) => r.data),
};
