import { describe, expect, it } from "vitest";

import { detectLanguageSwitch, recognitionLang } from "@/voice/voiceLanguage";

describe("voice language", () => {
  it("detects switch commands in English, Roman Urdu and Urdu", () => {
    expect(detectLanguageSwitch("switch to Urdu")).toBe("ur");
    expect(detectLanguageSwitch("urdu mein bolo")).toBe("ur");
    expect(detectLanguageSwitch("اردو")).toBe("ur");
    expect(detectLanguageSwitch("switch to english")).toBe("en");
    expect(detectLanguageSwitch("english mein bolo")).toBe("en");
    expect(detectLanguageSwitch("summarize this")).toBeNull();
  });

  it("maps languages to recognizer tags", () => {
    expect(recognitionLang("en")).toBe("en-US");
    expect(recognitionLang("ur")).toBe("ur-PK");
  });
});
