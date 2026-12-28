import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { StudySource } from "@/features/study/api";
import {
  DocumentAssistantView,
  OUTSIDE_NOTE,
  TRUNCATED_NOTE,
  type AssistantViewProps,
} from "@/features/study/components/DocumentAssistantPanel";

const files: StudySource[] = [
  {
    file_id: "f1",
    name: "bio.pdf",
    mime_type: "application/pdf",
    origin: "material",
    title: "Biology notes",
    audiobook_id: null,
  },
];

const noop = () => undefined;
const props = (over: Partial<AssistantViewProps> = {}): AssistantViewProps => ({
  files,
  fileId: "f1",
  chapter: "",
  question: "",
  withoutDocument: false,
  status: "idle",
  message: "",
  result: null,
  playing: false,
  language: "en",
  onLanguage: noop,
  onFile: noop,
  onChapter: noop,
  onQuestion: noop,
  onToggleWithout: noop,
  onSummarize: noop,
  onAsk: noop,
  onAskByVoice: noop,
  onPlayAnswer: noop,
  onGenerateQuiz: noop,
  ...over,
});

const html = (over: Partial<AssistantViewProps> = {}) =>
  renderToStaticMarkup(<DocumentAssistantView {...props(over)} />);

describe("DocumentAssistantView: controls", () => {
  const out = html();

  it("renders the file selector with the class files", () => {
    expect(out).toContain("<select");
    expect(out).toContain("Biology notes");
    expect(out).toMatch(/<label[^>]*>Document<\/label>/);
  });

  it("renders the summarize, quiz, ask, voice and play buttons", () => {
    for (const name of [
      "Summarize",
      "Generate quiz",
      "Ask",
      "Ask by voice",
      "Play answer",
    ]) {
      expect(out).toMatch(new RegExp(`<button[^>]*>${name}</button>`));
    }
  });

  it("renders the chapter input, question input and the toggle, each with a label", () => {
    expect(out).toContain("Chapter number (optional)");
    expect(out).toContain("Ask a question");
    expect(out).toMatch(/type="checkbox"/);
    expect(out).toContain("Ask without a document");
    expect(out).toContain("Voice language");
  });

  it("is keyboard friendly: native buttons, a real form, no positive tabindex, no click-only divs", () => {
    expect(out).toContain("<form");
    expect(out).toMatch(/<button[^>]*type="submit"[^>]*>Ask<\/button>/);
    expect(out).not.toMatch(/tabindex="[1-9]/i);
    expect(out).not.toMatch(/<div[^>]*onclick/i);
    // only the result heading is programmatically focusable (focus target)
    expect(out.match(/tabindex="-1"/gi)).toHaveLength(1);
  });

  it("disables document actions until a file is chosen, and with 'ask without a document'", () => {
    expect(html({ fileId: "" })).toMatch(
      /<button[^>]*disabled=""[^>]*>Summarize<\/button>/,
    );
    expect(html({ withoutDocument: true })).toMatch(
      /<button[^>]*disabled=""[^>]*>Generate quiz<\/button>/,
    );
    expect(html({ withoutDocument: true })).toMatch(/<select[^>]*disabled=""/);
  });

  it("shows Stop audio while the answer plays", () => {
    expect(html({ playing: true })).toMatch(
      /<button[^>]*>Stop audio<\/button>/,
    );
  });
});

describe("DocumentAssistantView: live region and notes", () => {
  it("has one polite status region that holds the progress message", () => {
    const out = html({ status: "loading", message: "Working on it…" });
    expect(out).toMatch(
      /<div[^>]*role="status"[^>]*aria-live="polite"[^>]*>[\s\S]*Working on it…/,
    );
  });

  it("puts the summary inside the live region, with the truncated note", () => {
    const out = html({
      status: "done",
      message: "Summary ready.",
      result: { kind: "summary", text: "Plants make food.", truncated: true },
    });
    const region = /role="status"[\s\S]*$/.exec(out)?.[0] ?? "";
    expect(region).toContain("Plants make food.");
    expect(region).toContain(TRUNCATED_NOTE);
    expect(TRUNCATED_NOTE).toBe(
      "This summary covers the beginning and end. Pick a chapter for more detail.",
    );
    expect(out).toContain(">Summary</h3>");
  });

  it("omits the truncated note for a full summary", () => {
    const out = html({
      result: { kind: "summary", text: "Short doc.", truncated: false },
    });
    expect(out).not.toContain(TRUNCATED_NOTE);
  });

  it("shows the outside-material notice in words, not just color", () => {
    const out = html({
      result: {
        kind: "answer",
        question: "Q",
        text: "Paris.",
        outsideMaterial: true,
      },
    });
    expect(out).toContain(OUTSIDE_NOTE);
    expect(
      html({
        result: {
          kind: "answer",
          question: "Q",
          text: "Yes.",
          outsideMaterial: false,
        },
      }),
    ).not.toContain(OUTSIDE_NOTE);
  });

  it("shows errors as an alert", () => {
    expect(
      html({ result: { kind: "error", text: "Please wait a moment and try again." } }),
    ).toMatch(/role="alert"[^>]*>Please wait a moment and try again\./);
  });
});
