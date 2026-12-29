"""Offline Urdu speech, and mixed Urdu + English text split by script.

Voice (both parts allow commercial use)
---------------------------------------
* Acoustic model: ``AhsanTalal/urdu-matcha-tts`` (Matcha-TTS, Apache-2.0),
  trained on UrduSpeech (from AI4Bharat Rasa, CC-BY-4.0: credit AI4Bharat).
* Vocoder: ``BSC-LT/vocos-mel-22khz`` ONNX (Apache-2.0), made for Matcha mels.
* Both run with ONNX Runtime on the CPU; no GPU, no internet after download
  (``python -m app.ai.download_urdu_voice``).

Text handling
-------------
* ``split_by_script`` cuts "Python میں loop کیا ہے؟" into English and Urdu
  runs. ``inline_english`` then rewrites short English runs (up to 4 words,
  no code) in Urdu script (پائتھن، لوپ; see ``urdu_translit``), so a mixed
  sentence is spoken in ONE pass by the Urdu voice: no pause and no broken
  melody at the switch. Longer English passages keep the English voice; those
  joins are smoothed (silence trimmed, matched loudness, a pause only where
  the text has punctuation).
* Numbers inside Urdu are spoken as Urdu words (85 -> پچاسی), because the Urdu
  model only knows letters.
"""

from __future__ import annotations

import io
import json
import logging
import re
import threading
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

logger = logging.getLogger("educonnect.tts.urdu")

SAMPLE_RATE = 22050
N_FFT, HOP = 1024, 256
MAX_CHARS_PER_CALL = 250

MATCHA_FILE = "matcha_tts.onnx"
VOCAB_FILE = "vocab.json"
VOCODER_FILE = "vocos-mel-22khz.onnx"

# --------------------------------------------------------------------------- #
# Script detection and splitting (pure)
# --------------------------------------------------------------------------- #
_URDU_CHAR = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
_LATIN_CHAR = re.compile(r"[A-Za-z]")


def has_urdu(text: str) -> bool:
    return bool(_URDU_CHAR.search(text))


@dataclass(slots=True)
class Run:
    lang: str  # "ur" | "en"
    text: str


def split_by_script(text: str) -> list[Run]:
    """Cut text into Urdu and English runs. Spaces, digits and punctuation
    stay with the run they follow (or the next one, at the start)."""
    runs: list[Run] = []
    pending = ""  # neutral characters before the first letter
    for ch in text:
        if _URDU_CHAR.match(ch):
            lang = "ur"
        elif _LATIN_CHAR.match(ch):
            lang = "en"
        else:
            if runs:
                runs[-1].text += ch
            else:
                pending += ch
            continue
        if runs and runs[-1].lang == lang:
            runs[-1].text += ch
        else:
            runs.append(Run(lang, pending + ch))
            pending = ""
    if pending and not runs:
        runs.append(Run("en", pending))
    return [r for r in runs if r.text.strip()]


INLINE_ENGLISH_MAX_WORDS = 4
_ENGLISH_WORD = re.compile(r"[A-Za-z]+")
_CODE_CHARS = re.compile(r"[(){}\[\]=<>_/\\\"`+*#@$%^&|~]")


def _speak_inline(text: str, max_words: int) -> bool:
    words = _ENGLISH_WORD.findall(text)
    return 0 < len(words) <= max_words and not _CODE_CHARS.search(text)


def inline_english(runs: list[Run], max_words: int = INLINE_ENGLISH_MAX_WORDS) -> list[Run]:
    """Short English runs in Urdu text -> Urdu script, merged with the Urdu around them."""
    if not any(r.lang == "ur" for r in runs):
        return runs
    from app.ai.urdu_translit import english_to_urdu_script

    out: list[Run] = []
    for run in runs:
        if run.lang == "en" and _speak_inline(run.text, max_words):
            urdu = english_to_urdu_script(run.text)
            if urdu:
                run = Run("ur", urdu)
        if out and out[-1].lang == run.lang:
            out[-1].text += run.text
        else:
            out.append(Run(run.lang, run.text))
    return out


# --------------------------------------------------------------------------- #
# Urdu numbers (pure)
# --------------------------------------------------------------------------- #
_UR_0_99 = ["صفر", "ایک", "دو", "تین", "چار", "پانچ", "چھ", "سات", "آٹھ", "نو", "دس", "گیارہ", "بارہ", "تیرہ", "چودہ", "پندرہ", "سولہ", "سترہ", "اٹھارہ", "انیس", "بیس", "اکیس", "بائیس", "تئیس", "چوبیس", "پچیس", "چھبیس", "ستائیس", "اٹھائیس", "انتیس", "تیس", "اکتیس", "بتیس", "تینتیس", "چونتیس", "پینتیس", "چھتیس", "سینتیس", "اڑتیس", "انتالیس", "چالیس", "اکتالیس", "بیالیس", "تینتالیس", "چوالیس", "پینتالیس", "چھیالیس", "سینتالیس", "اڑتالیس", "انچاس", "پچاس", "اکیاون", "باون", "ترپن", "چون", "پچپن", "چھپن", "ستاون", "اٹھاون", "انسٹھ", "ساٹھ", "اکسٹھ", "باسٹھ", "تریسٹھ", "چونسٹھ", "پینسٹھ", "چھیاسٹھ", "سڑسٹھ", "اڑسٹھ", "انہتر", "ستر", "اکہتر", "بہتر", "تہتر", "چوہتر", "پچھتر", "چھہتر", "ستتر", "اٹھہتر", "اناسی", "اسی", "اکیاسی", "بیاسی", "تراسی", "چوراسی", "پچاسی", "چھیاسی", "ستاسی", "اٹھاسی", "نواسی", "نوے", "اکانوے", "بانوے", "ترانوے", "چورانوے", "پچانوے", "چھیانوے", "ستانوے", "اٹھانوے", "ننانوے"]
assert len(_UR_0_99) == 100

_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def urdu_number(n: int) -> str:
    """0 .. 99,99,99,999 in Urdu words (Indian grouping: ہزار، لاکھ، کروڑ)."""
    if n < 100:
        return _UR_0_99[n]
    parts: list[str] = []
    for value, word in ((10_000_000, "کروڑ"), (100_000, "لاکھ"), (1000, "ہزار"), (100, "سو")):
        if n >= value:
            count, n = divmod(n, value)
            parts.append(f"{urdu_number(count)} {word}")
    if n:
        parts.append(_UR_0_99[n])
    return " ".join(parts)


def urdu_digits_to_words(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        digits = m.group(0)
        if len(digits) > 9:  # phone numbers and IDs: digit by digit
            return " ".join(_UR_0_99[int(d)] for d in digits)
        return f" {urdu_number(int(digits))} "

    return re.sub(r"\d+", repl, text.translate(_URDU_DIGITS))


def urdu_chunks(text: str, limit: int = MAX_CHARS_PER_CALL) -> list[str]:
    """Split long Urdu text at sentence or comma marks so each model call stays short."""
    pieces = re.split(r"(?<=[۔؟!?.،,])\s+", text.strip())
    out: list[str] = []
    cur = ""
    for p in pieces:
        while len(p) > limit:  # no punctuation at all: cut at a space
            cut = p.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if cur and len(cur) + len(p) + 1 > limit:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        out.append(cur)
    return [c for c in out if c]


def encode(text: str, vocab: dict[str, int]) -> np.ndarray:
    """Characters -> ids with a blank (0) between and around them, as the model was trained."""
    space = vocab.get(" ", 0)
    ids = [vocab.get(ch, space) for ch in text]
    seq = [0] * (2 * len(ids) + 1)
    seq[1::2] = ids
    return np.array([seq], dtype=np.int64)


# --------------------------------------------------------------------------- #
# Audio helpers (pure)
# --------------------------------------------------------------------------- #
def istft(spec: np.ndarray, n_fft: int = N_FFT, hop: int = HOP) -> np.ndarray:
    """Inverse STFT (Hann window, centred frames) for a complex [freq, frames] array."""
    window = np.hanning(n_fft + 1)[:-1].astype(np.float32)  # periodic Hann
    frames = np.fft.irfft(spec, n=n_fft, axis=0) * window[:, None]
    n_frames = frames.shape[1]
    length = n_fft + hop * (n_frames - 1)
    out = np.zeros(length, dtype=np.float32)
    norm = np.zeros(length, dtype=np.float32)
    for i in range(n_frames):
        s = i * hop
        out[s : s + n_fft] += frames[:, i]
        norm[s : s + n_fft] += window**2
    out /= np.maximum(norm, 1e-8)
    pad = n_fft // 2
    return out[pad : length - pad]


def to_wav(samples: np.ndarray, rate: int = SAMPLE_RATE) -> bytes:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data), "rb") as w:
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"Unsupported WAV sample width: {width}")
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return pcm, rate


def resample(samples: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or samples.size == 0:
        return samples
    n = round(samples.size * dst / src)
    return np.interp(np.linspace(0, samples.size - 1, n), np.arange(samples.size), samples).astype(np.float32)


def pause_after(text: str) -> int:
    """Pause (ms) after a piece of text when the next piece is another voice:
    a sentence break only where the text has one, otherwise just a breath."""
    t = text.rstrip()
    if not t:
        return 0
    if t[-1] in ".!?۔؟":
        return 300
    if t[-1] in ",،;؛:":
        return 150
    return 40


def trim_silence(pcm: np.ndarray, rate: int, floor_db: float = -40.0, keep_ms: int = 20) -> np.ndarray:
    """Cut the quiet lead-in and tail a voice adds around every clip."""
    if pcm.size == 0:
        return pcm
    peak = float(np.max(np.abs(pcm)))
    if peak <= 0:
        return pcm[:0]
    loud = np.nonzero(np.abs(pcm) > peak * 10 ** (floor_db / 20))[0]
    keep = int(rate * keep_ms / 1000)
    return pcm[max(0, loud[0] - keep) : min(pcm.size, loud[-1] + keep + 1)]


def _fade(pcm: np.ndarray, rate: int, ms: int = 8) -> np.ndarray:
    n = min(int(rate * ms / 1000), pcm.size // 2)
    if n > 1:
        pcm = pcm.copy()
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        pcm[:n] *= ramp
        pcm[-n:] *= ramp[::-1]
    return pcm


def _speech_level(pcm: np.ndarray) -> float:
    """RMS of the voiced part (ignores silence, so short clips compare fairly)."""
    if pcm.size == 0:
        return 0.0
    peak = float(np.max(np.abs(pcm)))
    voiced = pcm[np.abs(pcm) > peak * 0.05] if peak > 0 else pcm
    return float(np.sqrt(np.mean(voiced**2))) if voiced.size else 0.0


def join_wavs(wavs: list[bytes], gap_ms: int = 120, rate: int = SAMPLE_RATE, *,
              pauses_ms: list[int] | None = None, smooth: bool = False) -> bytes:
    """Join WAV clips (any rate) into one WAV at *rate*.

    ``pauses_ms[i]`` is the pause after clip i (default *gap_ms*). With *smooth*,
    each clip's own silence is trimmed, its edges faded (no clicks) and its
    loudness matched to the others, so two voices sound like one speaker.
    """
    clips = [resample(*read_wav(data), rate) for data in wavs]
    if smooth:
        clips = [_fade(trim_silence(c, rate), rate) for c in clips]
        levels = [lv for lv in (_speech_level(c) for c in clips) if lv > 0]
        target = float(np.median(levels)) if levels else 0.0
        for i, c in enumerate(clips):
            level = _speech_level(c)
            if target and level:
                gain = min(2.0, max(0.5, target / level))
                clips[i] = np.clip(c * gain, -1.0, 1.0)
    parts: list[np.ndarray] = []
    for i, clip in enumerate(clips):
        if i:
            ms = pauses_ms[i - 1] if pauses_ms and i - 1 < len(pauses_ms) else gap_ms
            parts.append(np.zeros(int(rate * ms / 1000), dtype=np.float32))
        parts.append(clip)
    return to_wav(np.concatenate(parts) if parts else np.zeros(1, dtype=np.float32), rate)


# --------------------------------------------------------------------------- #
# The voice
# --------------------------------------------------------------------------- #
class UrduMatchaVoice:
    """Matcha acoustic model + Vocos vocoder, both ONNX on CPU. Thread-safe."""

    def __init__(self, model_dir: Path, *, threads: int = 2, temperature: float = 0.667,
                 length_scale: float = 1.0) -> None:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        cpu = ["CPUExecutionProvider"]
        self.vocab: dict[str, int] = json.loads((model_dir / VOCAB_FILE).read_text(encoding="utf-8"))
        self.acoustic = ort.InferenceSession(str(model_dir / MATCHA_FILE), sess_options=opts, providers=cpu)
        self.vocoder = ort.InferenceSession(str(model_dir / VOCODER_FILE), sess_options=opts, providers=cpu)
        self.scales = np.array([temperature, length_scale], dtype=np.float32)
        self._acoustic_inputs = {i.name for i in self.acoustic.get_inputs()}
        self._vocoder_input = self.vocoder.get_inputs()[0].name
        self._lock = threading.Lock()

    def _mel(self, text: str) -> np.ndarray:
        x = encode(text, self.vocab)
        feeds = {"x": x, "x_lengths": np.array([x.shape[1]], dtype=np.int64), "scales": self.scales}
        if "spks" in self._acoustic_inputs:
            feeds["spks"] = np.zeros(1, dtype=np.int64)
        outputs = self.acoustic.run(None, {k: v for k, v in feeds.items() if k in self._acoustic_inputs})
        mel = outputs[0]
        if len(outputs) > 1:  # trim padding to the real length
            mel = mel[..., : int(np.asarray(outputs[1]).reshape(-1)[0])]
        return mel.astype(np.float32)

    def _audio(self, mel: np.ndarray) -> np.ndarray:
        outs = self.vocoder.run(None, {self._vocoder_input: mel})
        if len(outs) == 1:  # the vocoder returns the waveform itself
            return np.asarray(outs[0], dtype=np.float32).reshape(-1)
        if len(outs) >= 3:  # magnitude + cos/sin of the phase (Vocos ONNX export)
            mag, x, y = (np.asarray(o)[0] for o in outs[:3])
            return istft(mag * (x + 1j * y))
        real, imag = (np.asarray(o)[0] for o in outs[:2])
        return istft(real + 1j * imag)

    def synthesize_wav(self, text: str) -> bytes:
        text = urdu_digits_to_words(text)
        missing = {ch for ch in text if ch not in self.vocab and not ch.isspace()} - _warned_chars
        if missing:  # spoken as a short space; logged once so the word list can be fixed
            _warned_chars.update(missing)
            logger.warning("Urdu voice has no sound for %s (in %r)", "".join(sorted(missing)), text[:60])
        clips: list[np.ndarray] = []
        gap = np.zeros(int(SAMPLE_RATE * 0.15), dtype=np.float32)
        with self._lock:
            for chunk in urdu_chunks(text):
                audio = self._audio(self._mel(chunk))
                peak = float(np.max(np.abs(audio))) if audio.size else 0.0
                if peak > 1.0:
                    audio = audio / peak
                if clips:
                    clips.append(gap)
                clips.append(audio)
        return to_wav(np.concatenate(clips) if clips else np.zeros(1, dtype=np.float32))


_warned_chars: set[str] = set()
_voice: UrduMatchaVoice | None = None
_voice_lock = threading.Lock()


def urdu_voice_files_present(model_dir: Path) -> bool:
    return all((model_dir / f).is_file() for f in (MATCHA_FILE, VOCAB_FILE, VOCODER_FILE))


def get_urdu_voice() -> UrduMatchaVoice | None:
    """The process-wide Urdu voice, or None when it is switched off or not downloaded."""
    global _voice
    from app.core.config import settings

    if not settings.URDU_TTS_ENABLED:
        return None
    if _voice is None:
        with _voice_lock:
            if _voice is None:
                model_dir = settings.URDU_TTS_DIR
                if not urdu_voice_files_present(model_dir):
                    logger.warning("Urdu voice not found in %s; run: python -m app.ai.download_urdu_voice", model_dir)
                    return None
                _voice = UrduMatchaVoice(model_dir, threads=settings.EMBEDDING_THREADS,
                                         length_scale=settings.URDU_TTS_LENGTH_SCALE)
                logger.info("Urdu voice loaded from %s", model_dir)
    return _voice
