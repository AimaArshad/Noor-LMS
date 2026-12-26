import { describe, expect, it } from "vitest";

import { splitForSpeech } from "@/lib/speechChunks";

describe("splitForSpeech", () => {
  it("returns nothing for blank text", () => {
    expect(splitForSpeech("   ")).toEqual([]);
  });

  it("keeps short text as one piece", () => {
    expect(splitForSpeech("Hello there. How are you?")).toEqual(["Hello there. How are you?"]);
  });

  it("splits at sentence boundaries within the limit", () => {
    const text = "One two three four. Five six seven eight. Nine ten eleven twelve.";
    const pieces = splitForSpeech(text, 45);
    expect(pieces).toEqual(["One two three four. Five six seven eight.", "Nine ten eleven twelve."]);
  });

  it("never exceeds the limit, even without punctuation", () => {
    const text = "word ".repeat(500);
    const pieces = splitForSpeech(text, 100);
    expect(pieces.length).toBeGreaterThan(1);
    for (const p of pieces) expect(p.length).toBeLessThanOrEqual(100);
    expect(pieces.join(" ").split(" ").length).toBe(500);
  });

  it("uses a shorter first piece so audio starts quickly", () => {
    const text = "Sentence number one is here. ".repeat(40);
    const [first, second] = splitForSpeech(text, 400, 100);
    expect(first.length).toBeLessThanOrEqual(100);
    expect(second.length).toBeGreaterThan(100);
  });
});
