/**
 * Split text into pieces that are safe to speak one after another.
 *
 * - Browser speechSynthesis (Chrome) silently stops long utterances after
 *   ~15 seconds, so replies must be spoken sentence by sentence.
 * - The server TTS endpoint accepts at most 5000 characters per request, and
 *   smaller pieces start playing sooner.
 *
 * Pieces end at sentence boundaries when possible; a sentence longer than
 * `max` is cut at a word boundary. `firstMax` lets the first piece be shorter
 * so audio starts quickly.
 */
export function splitForSpeech(text: string, max = 600, firstMax = max): string[] {
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return [];

  const sentences = clean.match(/[^.!?]+(?:[.!?]+["')\]]*|$)\s*/g) ?? [clean];
  const pieces: string[] = [];
  let buf = "";

  const limit = () => (pieces.length === 0 ? firstMax : max);
  const flush = () => {
    if (buf.trim()) pieces.push(buf.trim());
    buf = "";
  };

  for (const raw of sentences) {
    let sentence = raw.trim();
    if (!sentence) continue;
    // Hard-wrap a single over-long sentence.
    while (sentence.length > limit()) {
      flush();
      const lim = limit();
      let cut = sentence.lastIndexOf(" ", lim);
      if (cut < lim / 2) cut = lim;
      pieces.push(sentence.slice(0, cut).trim());
      sentence = sentence.slice(cut).trim();
    }
    if (buf && buf.length + 1 + sentence.length > limit()) flush();
    buf = buf ? `${buf} ${sentence}` : sentence;
  }
  flush();
  return pieces;
}
