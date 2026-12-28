import { describe, expect, it } from "vitest";

import { requestFromCommand } from "@/features/study/summaryRequest";
import type { VoiceCommandResponse } from "@/voice/voiceClient";

const chapters = [
  { id: "c1", seq: 0, title: "1. Motion" },
  { id: "c2", seq: 3, title: "2. Force" },
];

function cmd(
  target: Partial<VoiceCommandResponse["target"]>,
  mode?: string,
): VoiceCommandResponse {
  return {
    intent: "summarize",
    action: "summarize_file",
    speech: "",
    mode,
    target: {
      audiobook_id: null,
      section_seq: null,
      segment_seq: null,
      page: null,
      ...target,
    },
  };
}

describe("requestFromCommand", () => {
  it("maps a chapter number (section seq) to its section id", () => {
    expect(
      requestFromCommand(
        cmd({ scope: "chapter", section_seq: 3 }, "exam"),
        chapters,
        null,
        1,
      ),
    ).toEqual({
      mode: "exam",
      sectionId: "c2",
      nonce: 1,
    });
  });

  it("uses the chapter being played for 'this chapter'", () => {
    expect(
      requestFromCommand(cmd({ scope: "current" }), chapters, "c1", 1)
        .sectionId,
    ).toBe("c1");
  });

  it("defaults to a brief summary of the whole document", () => {
    expect(
      requestFromCommand(cmd({ scope: "document" }, "poem"), chapters, "c1", 1),
    ).toEqual({
      mode: "brief",
      sectionId: null,
      nonce: 1,
    });
  });
});
