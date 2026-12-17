import { describe, expect, it } from "vitest";

import { base64ToBlob, parseNdjson } from "./askEvents";

describe("parseNdjson", () => {
  it("returns complete lines as events and keeps the partial line", () => {
    const [events, rest] = parseNdjson(
      '{"type":"sources","route":"pages","pages":["2"]}\n{"type":"sentence","kind":"text","text":"Hi.","audio":""}\n{"type":"do',
    );
    expect(events.map((e) => e.type)).toEqual(["sources", "sentence"]);
    expect(rest).toBe('{"type":"do');
  });

  it("skips blank and garbled lines", () => {
    const [events] = parseNdjson('\nnot json\n{"type":"done","answer":"x"}\n');
    expect(events).toEqual([{ type: "done", answer: "x" }]);
  });
});

describe("base64ToBlob", () => {
  it("decodes MP3 bytes", async () => {
    const blob = base64ToBlob(btoa("ID3"));
    expect(blob.type).toBe("audio/mpeg");
    expect(blob.size).toBe(3);
  });
});
