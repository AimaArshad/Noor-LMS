"""Urdu voice: script splitting, Urdu numbers, model plumbing, and mixed-language synthesis."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.ai import urdu_tts
from app.ai.urdu_tts import (
    encode,
    has_urdu,
    istft,
    join_wavs,
    read_wav,
    split_by_script,
    to_wav,
    urdu_chunks,
    urdu_digits_to_words,
    urdu_number,
)


def test_split_mixed_sentence() -> None:
    runs = split_by_script("Python میں loop کیا ہے؟")
    assert [(r.lang, r.text.strip()) for r in runs] == [
        ("en", "Python"), ("ur", "میں"), ("en", "loop"), ("ur", "کیا ہے؟"),
    ]
    assert not has_urdu("only English here") and has_urdu("سبق")


def test_split_keeps_leading_punctuation_and_numbers() -> None:
    runs = split_by_script("2. پہلا سبق")
    assert len(runs) == 1 and runs[0].lang == "ur" and runs[0].text.startswith("2.")


def test_urdu_numbers() -> None:
    assert urdu_number(0) == "صفر"
    assert urdu_number(85) == "پچاسی"
    assert urdu_number(100) == "ایک سو"
    assert urdu_number(1947) == "ایک ہزار نو سو سینتالیس"
    assert urdu_number(250000) == "دو لاکھ پچاس ہزار"
    assert "پچاسی" in urdu_digits_to_words("نمبر ۸۵ ہیں")  # Urdu digits too


def test_long_urdu_text_is_cut_at_sentence_marks() -> None:
    text = "یہ پہلا جملہ ہے۔ " * 40
    chunks = urdu_chunks(text, limit=100)
    assert len(chunks) > 1 and all(len(c) <= 100 for c in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


def test_encode_puts_blanks_between_characters() -> None:
    ids = encode("اب", {" ": 1, "ا": 5, "ب": 6})
    assert ids.tolist() == [[0, 5, 0, 6, 0]]
    assert encode("x", {" ": 1}).tolist() == [[0, 1, 0]]  # unknown -> space


def test_istft_inverts_a_stft() -> None:
    n_fft, hop = 1024, 256
    t = np.arange(22050) / 22050
    sig = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    padded = np.pad(sig, n_fft // 2, mode="reflect")
    win = np.hanning(n_fft + 1)[:-1]
    frames = [padded[i : i + n_fft] * win for i in range(0, len(padded) - n_fft + 1, hop)]
    spec = np.fft.rfft(np.array(frames).T, axis=0)
    out = istft(spec, n_fft, hop)
    n = min(len(out), len(sig)) - n_fft
    assert np.max(np.abs(out[n_fft:n] - sig[n_fft:n])) < 1e-3


def test_join_wavs_resamples_and_adds_a_pause() -> None:
    a = to_wav(np.zeros(16000, dtype=np.float32), 16000)  # 1 s at 16 kHz
    b = to_wav(np.zeros(22050, dtype=np.float32), 22050)  # 1 s at 22.05 kHz
    pcm, rate = read_wav(join_wavs([a, b], gap_ms=100))
    assert rate == 22050 and abs(len(pcm) - int(22050 * 2.1)) < 5


class _Out:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeAcoustic:
    def get_inputs(self):
        return [_Out("x"), _Out("x_lengths"), _Out("scales")]

    def run(self, _, feeds):
        frames = feeds["x"].shape[1]
        return [np.ones((1, 80, frames + 5), dtype=np.float32), np.array([frames], dtype=np.int64)]


class FakeVocoder:
    def get_inputs(self):
        return [_Out("mels")]

    def run(self, _, feeds):
        frames = feeds["mels"].shape[2]
        mag = np.full((1, 513, frames), 0.01, dtype=np.float32)
        return [mag, np.ones_like(mag), np.zeros_like(mag)]


def _fake_voice() -> urdu_tts.UrduMatchaVoice:
    import threading

    v = object.__new__(urdu_tts.UrduMatchaVoice)
    v.vocab = {" ": 1, "س": 2, "ب": 3, "ق": 4}
    v.acoustic, v.vocoder = FakeAcoustic(), FakeVocoder()
    v.scales = np.array([0.667, 1.0], dtype=np.float32)
    v._acoustic_inputs, v._vocoder_input, v._lock = {"x", "x_lengths", "scales"}, "mels", threading.Lock()
    return v


def test_voice_pipeline_produces_wav() -> None:
    pcm, rate = read_wav(_fake_voice().synthesize_wav("سبق ۲"))
    assert rate == 22050 and len(pcm) > 0


@pytest.mark.asyncio
async def test_mixed_text_uses_both_voices(monkeypatch, tmp_path: Path) -> None:
    from app.services import tts_service

    spoken: list[str] = []

    class FakePiper(tts_service.TTSProvider):
        name = "piper"

        async def synthesize(self, text: str, *, voice: str | None = None) -> bytes:
            spoken.append(text.strip())
            return to_wav(np.zeros(1600, dtype=np.float32), 16000)

        def list_voices(self):
            return [tts_service.VoiceInfo(id="en", name="en", language="en", provider="piper")]

        def default_voice(self) -> str:
            return "en"

    voice = _fake_voice()
    monkeypatch.setattr(urdu_tts, "get_urdu_voice", lambda: voice)
    monkeypatch.setattr(tts_service.settings, "TTS_CACHE_DIR", tmp_path)

    async def fake_mp3(wav: bytes) -> bytes:
        return b"ID3" + wav[:10]

    monkeypatch.setattr(tts_service, "transcode_to_mp3", fake_mp3)
    svc = tts_service.TTSService(providers=[FakePiper()])
    mp3 = await svc.synthesize("Python میں loop")
    assert mp3.startswith(b"ID3")
    assert spoken == []  # short English words stay in the Urdu voice (no switch, no pause)

    long_english = "The loop runs five times and prints each number."
    await svc.synthesize(f"یہ دیکھیں: {long_english} پھر آگے")
    assert spoken == [long_english]  # a full English sentence keeps the English voice


@pytest.mark.asyncio
async def test_without_urdu_voice_falls_back_to_normal_chain(monkeypatch, tmp_path: Path) -> None:
    from app.services import tts_service

    monkeypatch.setattr(urdu_tts, "get_urdu_voice", lambda: None)
    monkeypatch.setattr(tts_service.settings, "TTS_CACHE_DIR", tmp_path)

    class Plain(tts_service.TTSProvider):
        name = "piper"

        async def synthesize(self, text: str, *, voice: str | None = None) -> bytes:
            return to_wav(np.zeros(10, dtype=np.float32))

        def list_voices(self):
            return []

        def default_voice(self) -> str:
            return "en"

    async def fake_mp3(wav: bytes) -> bytes:
        return b"ID3plain"

    monkeypatch.setattr(tts_service, "transcode_to_mp3", fake_mp3)
    assert await tts_service.TTSService(providers=[Plain()]).synthesize("سبق") == b"ID3plain"


def test_voice_files_check(tmp_path: Path) -> None:
    assert not urdu_tts.urdu_voice_files_present(tmp_path)
    for f in (urdu_tts.MATCHA_FILE, urdu_tts.VOCODER_FILE):
        (tmp_path / f).write_bytes(b"x")
    (tmp_path / urdu_tts.VOCAB_FILE).write_text(json.dumps({" ": 1}))
    assert urdu_tts.urdu_voice_files_present(tmp_path)


def test_urdu_sentences_are_split_for_segments() -> None:
    from app.services.segmenter import _split_sentences

    assert _split_sentences("پہلا جملہ۔ دوسرا جملہ؟ تیسرا") == ["پہلا جملہ۔", "دوسرا جملہ؟", "تیسرا"]


# --------------------------------------------------------------------------- #
# Smooth Urdu / English switching
# --------------------------------------------------------------------------- #
def test_short_english_words_are_written_in_urdu_and_merged() -> None:
    runs = urdu_tts.inline_english(split_by_script("Python میں loop کیا ہے؟"))
    assert [(r.lang, r.text) for r in runs] == [("ur", "پائتھن میں لوپ کیا ہے؟")]


def test_abbreviations_are_spelt_by_letter_name() -> None:
    from app.ai.urdu_translit import word_to_urdu

    assert word_to_urdu("CPU") == "سی پی یو"
    assert word_to_urdu("RAM") == "ریم"


def test_code_and_long_english_keep_the_english_voice() -> None:
    code = urdu_tts.inline_english(split_by_script("for i in range(1, 6): کا مطلب"))
    assert code[0].lang == "en"
    long = urdu_tts.inline_english(split_by_script("دیکھیں: The loop runs five times and prints. پھر"))
    assert [r.lang for r in long] == ["ur", "en", "ur"]


def test_english_text_alone_is_unchanged() -> None:
    runs = split_by_script("Hello class")
    assert urdu_tts.inline_english(runs) == runs


def test_sounds_are_written_in_urdu_letters() -> None:
    from app.ai.urdu_translit import sounds_to_urdu

    assert sounds_to_urdu("tˈiːtʃɚ", "teacher") == "ٹیچر"
    assert sounds_to_urdu("wˈɔːɾɚ", "water") == "واٹر"  # American flap -> ٹ from the spelling
    assert sounds_to_urdu("pˈaɪθən", "python") == "پائتھن"
    assert sounds_to_urdu("vˈɔɪs", "voice") == "وائس"
    assert sounds_to_urdu("bˈɔːɹd", "board") == "بورڈ"


def test_unknown_word_without_espeak_keeps_english_voice(monkeypatch) -> None:
    from app.ai import urdu_translit

    urdu_translit.word_to_urdu.cache_clear()
    monkeypatch.setattr(urdu_translit, "_english_sounds", lambda w: None)
    assert urdu_translit.english_to_urdu_script("zyxwords") is None
    urdu_translit.word_to_urdu.cache_clear()


def test_pause_only_where_text_has_punctuation() -> None:
    assert urdu_tts.pause_after("یہ دیکھیں ") == 40
    assert urdu_tts.pause_after("یہ دیکھیں، ") == 150
    assert urdu_tts.pause_after("Done. ") == 300


def test_smooth_join_trims_silence_and_matches_loudness() -> None:
    rate = 22050
    tone = np.sin(np.linspace(0, 200 * np.pi, rate // 2)).astype(np.float32)
    quiet = np.concatenate([np.zeros(rate // 2, np.float32), tone * 0.1, np.zeros(rate // 2, np.float32)])
    loud = tone * 0.5
    pcm, _ = read_wav(join_wavs([to_wav(loud), to_wav(quiet)], pauses_ms=[40], smooth=True))
    # 0.5 s + 40 ms + 0.5 s (+ small margins): the 1 s of silence around the quiet clip is gone
    assert len(pcm) < rate * 1.15
    first, second = pcm[: rate // 2], pcm[-rate // 2 :]
    assert abs(np.max(np.abs(first)) - np.max(np.abs(second))) < 0.15  # quiet clip raised toward the other


def test_urdu_pdf_text_layer_is_read_from_images() -> None:
    from app.services.structure_extraction import has_rtl_script

    assert has_rtl_script(["پانی کا چکر وہ عمل ہے جس میں پانی گردش کرتا ہے"])
    assert has_rtl_script(["ﺳﺎ ٔ  ﺲ ﻛﮯ   ﻮ  ﺲ، ﺣ ﻤﺎﻋ   ﮨﺴ   ﻢ ﻛﺎ ﺣ ﻜﺮ وہ ﻋﻤﻞ"])  # shaped glyphs
    assert not has_rtl_script(["Programming basics: a loop repeats a task."])


def test_urdu_headings_are_announced_in_urdu() -> None:
    from app.services.structure_extraction import heading_prefix

    assert heading_prefix(2, "باب 1: پانی کا چکر") == "عنوان"
    assert heading_prefix(1, "سائنس کے نوٹس") == "باب"
    assert heading_prefix(2, "Loops") == "Topic"
