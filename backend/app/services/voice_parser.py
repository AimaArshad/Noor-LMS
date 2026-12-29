"""``parse_command`` — convert a voice transcript into a structured Command.

Design
------
* Pure functions; no I/O, no DB.  Easily unit-tested.
* Table-driven: each intent is detected by one or more regex patterns tried
  in priority order.
* Spoken numbers ("twenty three", "1st", "2nd") are normalised to integers.
* rapidfuzz is used by the caller (voice_command_service) for fuzzy matching
  of book/class/topic names against the DB; this module only extracts the
  raw text tokens from the transcript.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# Spoken-number normalisation
# ---------------------------------------------------------------------------

_ONES: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

_ORDINAL_MAP: dict[str, int] = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
    "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6,
    "seventh": 7, "7th": 7, "eighth": 8, "8th": 8, "ninth": 9, "9th": 9,
    "tenth": 10, "10th": 10, "eleventh": 11, "11th": 11, "twelfth": 12,
    "12th": 12,
}

_HUNDRED = "hundred"
_AND_RE = re.compile(r"\band\b", re.IGNORECASE)


def _word_to_int(text: str) -> int | None:
    """Convert a spoken-number string to int, or return None."""
    text = text.strip().lower()
    if text.isdigit():
        return int(text)
    if text in _ORDINAL_MAP:
        return _ORDINAL_MAP[text]

    # Remove filler "and" ("one hundred and three")
    text = _AND_RE.sub("", text)
    tokens = text.split()

    total = 0
    current = 0
    matched_any = False

    for tok in tokens:
        tok = tok.strip()
        if not tok:
            continue
        if tok in _ONES:
            current += _ONES[tok]
            matched_any = True
        elif tok == _HUNDRED:
            if current == 0:
                current = 1
            current *= 100
            matched_any = True
        elif tok in _ORDINAL_MAP:
            current += _ORDINAL_MAP[tok]
            matched_any = True
        else:
            return None  # unrecognised token

    total += current
    return total if matched_any else None


# ---------------------------------------------------------------------------
# Class/year normalisation ("1st year" → "1st year", "class 10" → "class 10")
# ---------------------------------------------------------------------------

_CLASS_PATTERNS = [
    re.compile(r"\b(class\s+\d+|year\s+\d+|\d+(?:st|nd|rd|th)\s+year|grade\s+\d+)\b", re.IGNORECASE),
]

def _extract_class(text: str) -> str | None:
    for pat in _CLASS_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(0).strip()
    return None


# ---------------------------------------------------------------------------
# Intent patterns (tried in ORDER — first match wins)
# ---------------------------------------------------------------------------
# Each entry: (intent_name, compiled_regex, named_groups_to_extract)
# Named groups used:
#   num        — chapter/page number (may be digit or word)
#   seconds    — seconds for forward/backward (may be digit or word)
#   topic      — arbitrary topic text
#   book       — book/audiobook name hint

_N = r"(?P<num>\d+|[a-z]+(?:\s+(?!(?:in|of|from)\b)[a-z]+)*)"  # number: digits or spoken words, stops before "in/of/from"
_S = r"(?P<seconds>\d+|[a-z][\w ]*)"    # seconds token
_B = r"(?:\s+(?:in|of|from)\s+(?P<book>.+))?"  # optional "in <book>" suffix (greedy to EOL)

# ORDER MATTERS: more specific → less specific
_INTENT_TABLE: list[tuple[str, re.Pattern[str]]] = [
    # --- navigation ---
    ("where_am_i",   re.compile(r"\b(where am i|current position|where are we|where's this)\b", re.IGNORECASE)),
    ("help",         re.compile(r"^(help|what can (you|i) (say|do)|commands)$", re.IGNORECASE)),

    # --- study assistant: new intents (all before go_chapter / play / stop) ---
    ("stop_speech",  re.compile(
        r"\b(stop\s+(?:reading|speaking|talking)|cancel|be\s+quiet)\b", re.IGNORECASE)),
    ("read_summary", re.compile(
        r"\b(?:read|play|repeat)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:\w+\s+)?summary\b", re.IGNORECASE)),
    ("generate_quiz", re.compile(r"\b(?:quiz|test\s+me)\b", re.IGNORECASE)),
    ("ask_prefix",   re.compile(
        r"^(?:ask(?:\s+(?:me\s+)?(?:a|the|my))?\s+question|i\s+have\s+(?:a\s+)?question|question)"
        r"\b\s*[:,]?\s*(?P<q>.*)$", re.IGNORECASE)),

    # --- study assistant (before go_chapter: "summarize chapter 3") ---
    ("summarize",    re.compile(
        r"\b(summari[sz]e|summary|sum up|key points|exam notes|revision notes|revise)\b"
        r"|\bwhat(?:'s|\s+is)\s+(?:this\s+|the\s+)?(?:chapter|book|document|lesson)\b.*\babout\b",
        re.IGNORECASE,
    )),
    # ask: a question about the open book ("what is on page 4?", "explain the code on page 2",
    # "where is kindness first mentioned?"). Checked before page/chapter navigation so a
    # question that mentions a page is answered, not treated as "go to page".
    ("ask", re.compile(
        r"^(?:(?:ask|question|i\s+have\s+a\s+question)\b[\s,:]*(?P<question>.+)"
        r"|(?P<q2>(?:what|what's|whats|why|how|who|whom|whose|when|which"
        r"|where\s+(?:is|are|was|were|does|do|did)"
        r"|explain|can\s+you\s+explain|could\s+you\s+explain|meaning\s+of"
        r"|describe|define|tell\s+me|compare|is|are|does"
        r"|write|list|give\s+me|in\s+which)\b.*))$",
        re.IGNORECASE,
    )),
    ("next_chapter", re.compile(r"\b(next chapter|skip chapter|forward chapter)\b", re.IGNORECASE)),
    ("previous_chapter", re.compile(r"\b(previous chapter|last chapter|back chapter|go back a chapter)\b", re.IGNORECASE)),

    # go_chapter: "go to chapter 3", "chapter 3 in physics", "open chapter two"
    ("go_chapter",   re.compile(
        r"\b(?:go\s+to\s+|open\s+|jump\s+to\s+)?chapter\s+" + _N + _B,
        re.IGNORECASE,
    )),

    # go_page
    ("go_page",      re.compile(
        r"\b(?:go\s+to\s+|open\s+|jump\s+to\s+)?page\s+" + _N + _B,
        re.IGNORECASE,
    )),

    # play_topic: "play topic waves and motion", "find topic introduction"
    ("play_topic",   re.compile(
        r"\b(?:play|find|search|go\s+to)\s+topic\s+(?P<topic>.+)",
        re.IGNORECASE,
    )),

    # --- speed ---
    ("faster",  re.compile(r"\b(speed\s*up|faster|increase speed|go faster)\b", re.IGNORECASE)),
    ("slower",  re.compile(r"\b(slow\s*(?:down|er)|slower|decrease speed|go slower)\b", re.IGNORECASE)),

    # --- seek ---
    ("forward",  re.compile(
        r"\b(?:go\s+)?forward(?:\s+" + _S + r"\s+seconds?)?\b",
        re.IGNORECASE,
    )),
    ("backward", re.compile(
        r"\b(?:go\s+)?(?:backward|back(?:ward)?)(?:\s+" + _S + r"\s+seconds?)?\b",
        re.IGNORECASE,
    )),

    # --- playback ---
    ("resume", re.compile(r"\b(resume|continue|unpause)\b", re.IGNORECASE)),
    ("pause",  re.compile(r"\b(pause|hold|wait)\b", re.IGNORECASE)),
    ("stop",   re.compile(r"\b(stop|quit|exit|end)\b", re.IGNORECASE)),
    ("play",   re.compile(r"\b(play|start|begin|read)\b", re.IGNORECASE)),
]


_SUM_CHAPTER_RE = re.compile(r"\bchapter\s+" + _N + _B, re.IGNORECASE)
_SUM_CURRENT_RE = re.compile(r"\b(this|current|the)\s+(chapter|lesson|topic)\b", re.IGNORECASE)
_SUM_BOOK_RE = re.compile(r"\b(?:of|in|for|from)\s+(?:the\s+)?(?:book\s+)?(?P<book>.+)$", re.IGNORECASE)
_NOT_A_BOOK = re.compile(
    r"\b(chapter|this|it|book|document|lesson|topic|whole|everything|detail|depth|exam|revision|brief|short|notes)\b",
    re.IGNORECASE,
)


def _summary_params(text: str) -> dict[str, Any]:
    """mode (brief/detailed/exam), scope (document/chapter/current), chapter, book."""
    low = text.lower()
    if re.search(r"\b(exam|revision|revise|key points|important questions|test)\b", low):
        mode = "exam"
    elif re.search(r"\b(detail|detailed|in depth|long|full)\b", low):
        mode = "detailed"
    else:
        mode = "brief"

    params: dict[str, Any] = {"mode": mode, "scope": "document", "chapter": None, "book": None}
    m = _SUM_CHAPTER_RE.search(text)
    chapter = _word_to_int(m.group("num")) if m else None
    if chapter is not None:
        params["scope"], params["chapter"] = "chapter", chapter
    elif _SUM_CURRENT_RE.search(text):
        params["scope"] = "current"
    if m and m.group("book"):
        params["book"] = m.group("book").strip()
    else:
        b = _SUM_BOOK_RE.search(text)
        if b and not _NOT_A_BOOK.search(b.group("book")):
            params["book"] = b.group("book").strip()
    return params


_CHAPTER_ONE_RE = re.compile(
    r"\bchapter\s+(?P<n>\d+|(?:twenty|thirty|forty|fifty)(?:[\s-]\w+)?|[a-z]+)", re.IGNORECASE
)
_QCOUNT_RE = re.compile(r"\b(?P<n>\d+|[a-z]+)\s+questions?\b", re.IGNORECASE)
DEFAULT_QUIZ_QUESTIONS = 5
MAX_QUIZ_QUESTIONS = 10


def _chapter_number(text: str) -> int | None:
    """Chapter number from "chapter two" / "chapter 2" (None when absent)."""
    m = _CHAPTER_ONE_RE.search(text)
    if not m:
        return None
    raw = m.group("n").replace("-", " ")
    value = _word_to_int(raw)
    if value is None:  # "chapter two with ..." -> only the first word counts
        value = _word_to_int(raw.split()[0])
    return value


def _quiz_params(text: str) -> dict[str, Any]:
    count = DEFAULT_QUIZ_QUESTIONS
    m = _QCOUNT_RE.search(text)
    if m:
        value = _word_to_int(m.group("n"))
        if value:
            count = value
    return {
        "num_questions": max(1, min(count, MAX_QUIZ_QUESTIONS)),
        "chapter": _chapter_number(text),
    }



# ---------------------------------------------------------------------------
# Urdu voice commands (Urdu script and romanized "Roman Urdu")
# ---------------------------------------------------------------------------
# Urdu phrases are translated to the canonical English command, then parsed by the
# normal table below, so every intent behaves exactly the same in both languages.
# Replies stay English until Urdu speech is wired (accepted: language="ur").

_URDU_SCRIPT_RE = re.compile(r"[\u0600-\u06FF]")
_DIGITS_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

_UR_NUMBERS: dict[str, int] = {
    "ek": 1, "aik": 1, "ایک": 1, "do": 2, "دو": 2, "teen": 3, "تین": 3,
    "char": 4, "chaar": 4, "چار": 4, "panch": 5, "paanch": 5, "پانچ": 5,
    "chay": 6, "chhe": 6, "che": 6, "chhay": 6, "چھ": 6, "saat": 7, "سات": 7,
    "aath": 8, "ath": 8, "آٹھ": 8, "nau": 9, "نو": 9, "das": 10, "دس": 10,
}
_NUM = r"(?P<n>\d+|" + "|".join(sorted(map(re.escape, _UR_NUMBERS), key=len, reverse=True)) + r")"
_UR_CHAPTER_RE = re.compile(
    r"(?:\b(?:bab|baab)\b|باب)\s*(?:number\s*|نمبر\s*)?" + _NUM + r"(?!\w)"
    r"|(?<!\w)" + _NUM.replace("?P<n>", "?P<n2>") + r"\s*(?:number\s*|نمبر\s*)?(?:ka|ki|کا|کی)?\s*(?:\b(?:bab|baab)\b|باب)",
    re.IGNORECASE,
)
_UR_COUNT_RE = re.compile(_NUM + r"\s*(?:sawal(?:at)?|سوال(?:ات)?|questions?)", re.IGNORECASE)


def has_urdu_script(text: str) -> bool:
    return bool(_URDU_SCRIPT_RE.search(text))


def _ur_number(raw: str | None) -> int | None:
    if not raw:
        return None
    raw = raw.strip().lower()
    return int(raw) if raw.isdigit() else _UR_NUMBERS.get(raw)


def _ur_chapter(text: str) -> int | None:
    m = _UR_CHAPTER_RE.search(text)
    return _ur_number(m.group("n") or m.group("n2")) if m else None


_UR_STOP = re.compile(r"band\s+karo|parh(?:na|ne)?\s+band|\bchup\b|بند\s*کرو|پڑھنا\s*بند|خاموش", re.I)
_UR_PAUSE = re.compile(r"\bruko\b|ruk\s*jao|rukiye|رکو|رک\s*جاؤ|رکیے", re.I)
_UR_SUMMARY = re.compile(r"khula+sa|khulasah|summary|خلاصہ|خلاصه", re.I)
_UR_READ = re.compile(r"parh|sun(?:a|ao)\s*kar|پڑھ|سن", re.I)
_UR_EXAM = re.compile(r"imtihan|exam|امتحان|revision", re.I)
_UR_QUIZ = re.compile(r"\bquiz\b|کوئز|imtihan\s+lo|امتحان\s+لو|(?:mera|meri)\s+test|\btest\s+lo\b|ٹیسٹ", re.I)
_UR_ASK_ONLY = re.compile(
    r"^(?:(?:mera|meri)\s+)?(?:sawal|saval|sawaal)(?:\s+(?:poochna|puchna|poochhna|karna|pochna))?(?:\s+hai)?$"
    r"|^(?:میرا\s+)?سوال(?:\s+(?:پوچھنا|کرنا))?(?:\s+ہے)?$",
    re.I,
)
_UR_ASK_PREFIX = re.compile(r"^(?:sawal|saval|سوال)\s*[:،,]?\s+(?P<q>.+)$", re.I)
_UR_QUESTION_WORD = re.compile(
    r"\b(?:kya|kyun|kyon|kaise|kaun|kab|kahan|kitna|kitne|samjhao)\b|(?:^|\s)(?:کیا|کیوں|کیسے|کون|کب|کہاں|کتنا|کتنے|سمجھاؤ)(?:\s|$)",
    re.I,
)
_UR_SIMPLE: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"madad|مدد|kya\s+bol\s+sakta|کیا\s+بول", re.I), "help"),
    (re.compile(r"agla\s+bab|اگلا\s+باب", re.I), "next chapter"),
    (re.compile(r"pichla\s+bab|pichhla\s+bab|پچھلا\s+باب", re.I), "previous chapter"),
    (re.compile(r"main\s+kahan|میں\s+کہاں", re.I), "where am i"),
    (re.compile(r"jari\s+rakho|dobara\s+shuru|phir\s+se\s+chalao|جاری\s+رکھو|دوبارہ\s+شروع", re.I), "resume"),
    (re.compile(r"\btez\b|تیز", re.I), "faster"),
    (re.compile(r"dheere|dhire|آہستہ|دھیرے", re.I), "slower"),
    (re.compile(r"chalao|shuru\s+karo|چلاؤ|شروع\s*کرو", re.I), "play"),
]


def translate_urdu(text: str) -> str | None:
    """Canonical English command for an Urdu / Roman-Urdu utterance, or None."""
    t = " ".join(text.translate(_DIGITS_TRANS).strip().lower().split())
    t = re.sub(r"[.!?،؟]+$", "", t).strip()
    if not t:
        return None
    chapter = _ur_chapter(t)
    where = f" chapter {chapter}" if chapter else ""

    if _UR_STOP.search(t):
        return "stop reading"
    if _UR_PAUSE.search(t):
        return "pause"
    if _UR_SUMMARY.search(t):
        if _UR_READ.search(t) and not re.search(r"sun(?:a|ao)\b(?!\s*kar)|سنا(?!\s*کر)", t):
            return "read the summary"
        if _UR_EXAM.search(t):
            return f"exam notes for{where}" if chapter else "exam notes"
        return f"summarize{where}" if chapter else "summarize this"
    if _UR_QUIZ.search(t):
        count = _UR_COUNT_RE.search(t)
        n = _ur_number(count.group("n")) if count else None
        return f"quiz me with {n} questions" if n else "quiz me"
    if _UR_ASK_ONLY.match(t):
        return "ask a question"
    m = _UR_ASK_PREFIX.match(t)
    if m:
        return f"ask {m.group('q')}"
    for pattern, command in _UR_SIMPLE:
        if pattern.search(t):
            return command
    if chapter:
        return f"go to chapter {chapter}"
    if _UR_QUESTION_WORD.search(t):
        return f"ask {t}"
    return None


# ---------------------------------------------------------------------------
# Command dataclass
# ---------------------------------------------------------------------------

@dataclass
class Command:
    """Parsed voice command."""

    intent: str
    """One of the intent names defined in _INTENT_TABLE."""

    params: dict[str, Any] = field(default_factory=dict)
    """
    Intent-specific parameters:
    - go_chapter:    chapter (int|None), book (str|None), class_hint (str|None)
    - go_page:       page (int|None), book (str|None)
    - play_topic:    topic (str), book (str|None), class_hint (str|None)
    - forward/backward: seconds (int) — default 30
    - summarize:     mode, scope, chapter (int|None), book (str|None)
    - ask:           question (str), awaiting_question (bool, only for the "ask a question" prefix), chapter
    - generate_quiz: num_questions (1..10, default 5), chapter (int|None)
    - read_summary:  chapter (int|None), mode
    - stop_speech:   empty
    - all others:    empty
    """


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def parse_command(text: str, language: str = "en") -> Command:
    """Parse a voice transcript into a :class:`Command`.

    Strips leading/trailing whitespace, folds multiple spaces, then tries
    each pattern in ``_INTENT_TABLE`` in order.  Returns a ``Command`` with
    intent ``"unknown"`` if nothing matches.

    Args:
        text: Raw transcript string.

    Returns:
        A :class:`Command` with ``intent`` and ``params``.
    """
    text = " ".join(text.strip().split())  # normalise whitespace
    if language == "ur" or has_urdu_script(text):
        text = translate_urdu(text) or text

    for intent, pattern in _INTENT_TABLE:
        m = pattern.search(text)
        if m is None:
            continue

        gd = m.groupdict()
        params: dict[str, Any] = {}

        if intent in ("go_chapter",):
            raw_num = (gd.get("num") or "").strip()
            params["chapter"] = _word_to_int(raw_num)
            params["book"] = (gd.get("book") or "").strip() or None
            params["class_hint"] = _extract_class(text)

        elif intent == "go_page":
            raw_num = (gd.get("num") or "").strip()
            params["page"] = _word_to_int(raw_num)
            params["book"] = (gd.get("book") or "").strip() or None

        elif intent == "play_topic":
            params["topic"] = (gd.get("topic") or "").strip()
            params["book"] = (gd.get("book") or "").strip() or None
            params["class_hint"] = _extract_class(text)

        elif intent == "summarize":
            params.update(_summary_params(text))

        elif intent == "ask":
            params["question"] = (gd.get("question") or gd.get("q2") or text).strip()

        elif intent == "ask_prefix":
            intent = "ask"
            question = (gd.get("q") or "").strip()
            params["question"] = question
            params["awaiting_question"] = not question
            params["chapter"] = _chapter_number(question)

        elif intent == "generate_quiz":
            params.update(_quiz_params(text))

        elif intent == "read_summary":
            params["chapter"] = _chapter_number(text)
            params["mode"] = _summary_params(text)["mode"]

        elif intent in ("forward", "backward"):
            raw_s = (gd.get("seconds") or "").strip()
            params["seconds"] = _word_to_int(raw_s) if raw_s else 30
            if params["seconds"] is None:
                params["seconds"] = 30

        return Command(intent=intent, params=params)

    return Command(intent="unknown", params={})
