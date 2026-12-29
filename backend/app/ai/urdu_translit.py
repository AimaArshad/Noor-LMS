"""Write short English words in Urdu script, so the Urdu voice can say them.

Why
---
Speaking "Python میں loop کیا ہے؟" as three clips from two voices leaves a
pause at every switch, and each clip gets its own sentence melody, so a
mixed sentence sounds broken. Pakistani speakers say these words with an
Urdu accent anyway (پائتھن، لوپ), so short English words inside an Urdu
sentence are rewritten in Urdu script and the whole sentence is spoken in
one pass by the Urdu voice. Long English passages still use the English
voice (see ``urdu_tts.inline_english``).

How a word is written
---------------------
1. A word list with the usual Pakistani spellings (classroom, computing and
   everyday words). This is the most accurate path and is easy to extend.
2. Capital-letter abbreviations are spelt by letter name: CPU -> سی پی یو.
3. Any other word: its English pronunciation from eSpeak NG (bundled with
   Piper, offline) is turned into Urdu letters with fixed rules, so "teacher"
   follows the sound /tiːtʃɚ/ -> ٹیچر rather than the spelling.

Returns None when a word cannot be written; the caller then keeps the
English voice for it.
"""

from __future__ import annotations

import logging
import re
import threading
from functools import lru_cache

logger = logging.getLogger("educonnect.tts.urdu")

# --------------------------------------------------------------------------- #
# 1. Word list (lower case English -> Urdu script, as commonly written in Pakistan)
# --------------------------------------------------------------------------- #
LEXICON: dict[str, str] = {
    # programming
    "python": "پائتھن", "java": "جاوا", "javascript": "جاوا سکرپٹ", "html": "ایچ ٹی ایم ایل",
    "code": "کوڈ", "coding": "کوڈنگ", "program": "پروگرام", "programs": "پروگرامز",
    "programming": "پروگرامنگ", "programmer": "پروگرامر", "loop": "لوپ", "loops": "لوپس",
    "variable": "ویری ایبل", "variables": "ویری ایبلز", "function": "فنکشن", "functions": "فنکشنز",
    "list": "لسٹ", "lists": "لسٹس", "array": "ارے", "arrays": "ارےز", "string": "سٹرنگ",
    "strings": "سٹرنگز", "integer": "انٹیجر", "float": "فلوٹ", "boolean": "بولین",
    "print": "پرنٹ", "input": "ان پٹ", "output": "آؤٹ پٹ", "range": "رینج", "return": "ریٹرن",
    "if": "اف", "else": "ایلس", "elif": "ایلف", "while": "وائل", "for": "فور", "break": "بریک",
    "continue": "کنٹینیو", "true": "ٹرو", "false": "فالس", "none": "نن", "null": "نل",
    "class": "کلاس", "classes": "کلاسز", "object": "آبجیکٹ", "objects": "آبجیکٹس",
    "method": "میتھڈ", "import": "امپورٹ", "module": "ماڈیول", "library": "لائبریری",
    "syntax": "سنٹیکس", "error": "ایرر", "errors": "ایررز", "bug": "بگ", "debug": "ڈی بگ",
    "compiler": "کمپائلر", "algorithm": "الگورتھم", "algorithms": "الگورتھمز",
    "flowchart": "فلو چارٹ", "value": "ویلیو", "values": "ویلیوز", "index": "انڈیکس",
    "condition": "کنڈیشن", "statement": "سٹیٹمنٹ", "operator": "آپریٹر", "logic": "لاجک",
    "data": "ڈیٹا", "database": "ڈیٹا بیس", "file": "فائل", "files": "فائلز", "folder": "فولڈر",
    "software": "سافٹ ویئر", "hardware": "ہارڈ ویئر", "computer": "کمپیوٹر",
    "computers": "کمپیوٹرز", "laptop": "لیپ ٹاپ", "mobile": "موبائل", "phone": "فون",
    "keyboard": "کی بورڈ", "mouse": "ماؤس", "screen": "سکرین", "memory": "میموری",
    "internet": "انٹرنیٹ", "network": "نیٹ ورک", "server": "سرور", "website": "ویب سائٹ",
    "web": "ویب", "online": "آن لائن", "offline": "آف لائن", "email": "ای میل", "app": "ایپ",
    "upload": "اپ لوڈ", "download": "ڈاؤن لوڈ", "login": "لاگ ان", "password": "پاس ورڈ",
    "google": "گوگل", "video": "ویڈیو", "audio": "آڈیو", "audiobook": "آڈیو بک",
    # school
    "teacher": "ٹیچر", "teachers": "ٹیچرز", "student": "سٹوڈنٹ", "students": "سٹوڈنٹس",
    "school": "سکول", "college": "کالج", "university": "یونیورسٹی", "chapter": "چیپٹر",
    "page": "پیج", "pages": "پیجز", "book": "بک", "notes": "نوٹس", "test": "ٹیسٹ",
    "exam": "ایگزام", "quiz": "کوئز", "assignment": "اسائنمنٹ", "project": "پراجیکٹ",
    "lecture": "لیکچر", "topic": "ٹاپک", "example": "ایگزامپل", "question": "کوئسچن",
    "answer": "آنسر", "marks": "مارکس", "result": "رزلٹ", "science": "سائنس",
    "math": "میتھ", "maths": "میتھس", "physics": "فزکس", "chemistry": "کیمسٹری",
    "biology": "بائیولوجی", "english": "انگلش", "computer science": "کمپیوٹر سائنس",
    "total": "ٹوٹل", "average": "ایوریج", "sum": "سم", "number": "نمبر", "numbers": "نمبرز",
    "table": "ٹیبل", "diagram": "ڈایاگرام", "formula": "فارمولا", "step": "سٹیپ", "steps": "سٹیپس",
    # names and places often typed in English
    "ahmed": "احمد", "ahmad": "احمد", "ali": "علی", "ayesha": "عائشہ", "aisha": "عائشہ",
    "fatima": "فاطمہ", "muhammad": "محمد", "hassan": "حسن", "hussain": "حسین", "usman": "عثمان",
    "pakistan": "پاکستان", "lahore": "لاہور", "karachi": "کراچی", "islamabad": "اسلام آباد",
    "noorlms": "نور ایل ایم ایس",
    # everyday
    "ok": "اوکے", "okay": "اوکے", "sorry": "سوری", "please": "پلیز", "thank": "تھینک",
    "thanks": "تھینکس", "hello": "ہیلو", "the": "دی", "and": "اینڈ", "of": "آف", "is": "از",
}

# Abbreviations said as a word, not letter by letter.
SPOKEN_ABBREVIATIONS = {"RAM": "ریم", "ROM": "روم", "LAN": "لین", "WAN": "وین", "NASA": "ناسا",
                        "PIN": "پن", "SIM": "سم", "WIFI": "وائی فائی"}

# --------------------------------------------------------------------------- #
# 2. Letter names for abbreviations
# --------------------------------------------------------------------------- #
LETTER_NAMES = {
    "A": "اے", "B": "بی", "C": "سی", "D": "ڈی", "E": "ای", "F": "ایف", "G": "جی", "H": "ایچ",
    "I": "آئی", "J": "جے", "K": "کے", "L": "ایل", "M": "ایم", "N": "این", "O": "او", "P": "پی",
    "Q": "کیو", "R": "آر", "S": "ایس", "T": "ٹی", "U": "یو", "V": "وی", "W": "ڈبلیو", "X": "ایکس",
    "Y": "وائی", "Z": "زیڈ",
}

# --------------------------------------------------------------------------- #
# 3. Sound -> Urdu letters
# --------------------------------------------------------------------------- #
_CONSONANTS = {
    "p": "پ", "b": "ب", "t": "ٹ", "d": "ڈ", "k": "ک", "ɡ": "گ", "g": "گ", "f": "ف", "v": "و",
    "θ": "تھ", "ð": "د", "s": "س", "z": "ز", "ʃ": "ش", "ʒ": "ژ", "tʃ": "چ", "dʒ": "ج", "h": "ہ",
    "m": "م", "n": "ن", "l": "ل", "ɹ": "ر", "r": "ر", "w": "و", "j": "ی", "ŋ": "نگ", "x": "خ",
    "ʔ": "",
}
# vowel -> (word start, middle, word end)
_VOWELS = {
    "iː": ("ای", "ی", "ی"), "i": ("ای", "ی", "ی"), "ɪ": ("ا", "", "ی"), "ɨ": ("ا", "", "ی"),
    "eɪ": ("ای", "ی", "ے"), "e": ("ای", "ی", "ے"), "ɛ": ("ای", "ی", "ے"), "æ": ("ای", "ی", "ے"),
    "eə": ("ای", "ی", "ے"), "ɪə": ("ای", "ی", "یا"), "ʌ": ("ا", "", "ا"), "ə": ("ا", "", "ا"),
    "ɐ": ("ا", "", "ا"), "ɚ": ("ار", "ر", "ر"), "ɜː": ("ار", "ر", "ر"), "ɜ": ("ار", "ر", "ر"),
    "ɑː": ("آ", "ا", "ا"), "ɑ": ("آ", "ا", "ا"), "a": ("آ", "ا", "ا"), "ɔː": ("آ", "ا", "ا"),
    "ɔ": ("آ", "ا", "ا"), "ɒ": ("آ", "ا", "ا"), "oʊ": ("او", "و", "و"), "əʊ": ("او", "و", "و"),
    "o": ("او", "و", "و"), "oː": ("او", "و", "و"), "uː": ("او", "و", "و"), "u": ("او", "و", "و"),
    "ʉː": ("او", "و", "و"), "ʊ": ("ا", "", "و"), "ʊə": ("او", "و", "و"),
    "aɪ": ("آئ", "ائ", "ائی"), "aʊ": ("آؤ", "اؤ", "اؤ"), "ɔɪ": ("آئ", "وائ", "وائے"),
}
_AFTER_W = {"ɔɪ": ("آئ", "ائ", "ائے")}  # voice -> وائس, not ووائس
_TOKENS = sorted({*_CONSONANTS, *_VOWELS, "ɾ"}, key=len, reverse=True)
_SKIP = set("ˈˌːʲ̩-‿ ")


def _tokenize(ipa: str) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(ipa):
        if ipa[i] in _SKIP:
            i += 1
            continue
        for tok in _TOKENS:
            if ipa.startswith(tok, i):
                out.append(tok)
                i += len(tok)
                break
        else:
            raise ValueError(f"unknown sound {ipa[i]!r}")
    return out


def _flap_letters(word: str) -> list[str]:
    """The t/d letters of a spelling in order (tt, dd -> one; th, tch skipped)."""
    w = word.lower().replace("tch", "ch").replace("th", "")
    w = re.sub(r"tt+", "t", re.sub(r"dd+", "d", w))
    return [c for c in w if c in "td"]


def sounds_to_urdu(ipa: str, spelling: str = "") -> str:
    """eSpeak IPA for one word -> Urdu letters (Pakistani-English style)."""
    tokens = _tokenize(ipa)
    # American "flap" (water, data): pick ٹ or ڈ from the spelling.
    td_sounds = [i for i, t in enumerate(tokens) if t in ("t", "d", "ɾ")]
    letters = _flap_letters(spelling)
    flap = {}
    if len(letters) == len(td_sounds):
        flap = {i: ("ٹ" if c == "t" else "ڈ") for i, c in zip(td_sounds, letters, strict=True)}
    out: list[str] = []
    last = len(tokens) - 1
    for i, tok in enumerate(tokens):
        if tok == "ɾ":
            out.append(flap.get(i, "ٹ"))
        elif tok in _CONSONANTS:
            nxt = tokens[i + 1] if i < last else ""
            out.append("ن" if tok == "ŋ" and nxt in ("k", "ɡ", "g") else _CONSONANTS[tok])
        else:
            prev = tokens[i - 1] if i else ""
            start, middle, end = (_AFTER_W if prev in ("v", "w") and tok in _AFTER_W else _VOWELS)[tok]
            nxt = tokens[i + 1] if i < last else ""
            if tok in ("ɚ", "ɜː", "ɜ") and nxt in ("ɹ", "r"):
                start, middle, end = "ا", "", ""
            if tok in ("ɔː", "ɔ") and nxt in ("ɹ", "r"):  # board, for -> بورڈ، فور
                start, middle, end = "او", "و", "و"
            out.append(start if i == 0 else end if i == last else middle)
    return "".join(out)


_espeak = None
_espeak_lock = threading.Lock()


def _english_sounds(word: str) -> str | None:
    """Pronunciation of one English word from eSpeak NG (bundled with piper-tts)."""
    global _espeak
    try:
        with _espeak_lock:
            if _espeak is None:
                from piper.phonemize_espeak import ESPEAK_DATA_DIR, EspeakPhonemizer

                _espeak = EspeakPhonemizer(ESPEAK_DATA_DIR)
            sentences = _espeak.phonemize("en-us", word)
    except Exception as exc:  # noqa: BLE001  eSpeak missing or failed: keep the English voice
        logger.debug("eSpeak unavailable for %r: %s", word, exc)
        return None
    return "".join("".join(s) for s in sentences)


@lru_cache(maxsize=4096)
def word_to_urdu(word: str) -> str | None:
    """One English word (letters, maybe with 's) -> Urdu script, or None."""
    key = word.lower()
    if word.isupper() and word in SPOKEN_ABBREVIATIONS:
        return SPOKEN_ABBREVIATIONS[word]
    if key in LEXICON:
        return LEXICON[key]
    if key.endswith("'s") and key[:-2] in LEXICON:
        return LEXICON[key[:-2]] + "ز"
    if word.isupper() and 1 < len(word) <= 5:
        return " ".join(LETTER_NAMES[c] for c in word)
    if len(word) == 1:
        return LETTER_NAMES.get(word.upper())
    sounds = _english_sounds(word.replace("'", ""))
    if not sounds:
        return None
    try:
        return sounds_to_urdu(sounds, word) or None
    except ValueError as exc:
        logger.debug("No Urdu spelling for %r: %s", word, exc)
        return None


_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_PUNCT = {"?": "؟", ",": "،", ";": "؛", ".": "۔"}
_PUNCT_RE = re.compile(r"[?,;.](?=\s|$)")  # not the dot in 3.5


def english_to_urdu_script(text: str) -> str | None:
    """A short English phrase -> Urdu script; None if any word cannot be written."""
    # Two-word entries first (computer science).
    lowered = text.lower()
    for phrase, urdu in LEXICON.items():
        if " " in phrase and phrase in lowered:
            text = re.sub(re.escape(phrase), urdu, text, flags=re.IGNORECASE)
    failed = False

    def repl(m: re.Match[str]) -> str:
        nonlocal failed
        urdu = word_to_urdu(m.group(0))
        if urdu is None:
            failed = True
            return m.group(0)
        return urdu

    out = _WORD.sub(repl, text)
    return None if failed else _PUNCT_RE.sub(lambda m: _PUNCT[m.group(0)], out)
