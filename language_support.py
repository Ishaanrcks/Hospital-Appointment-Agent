"""Multilingual / code-switched speech (Feature 8) - pure logic, OFF by default.

Enable with ENABLE_MULTILINGUAL=true. With the flag off nothing here changes
behaviour: STT stays `en-US`, the call language stays English, and normalize.py
runs on every reply exactly as before.

What the feature guide got wrong (verified against the vendors' docs):
  * Rime Coda voices each serve ONE language, so Hindi needs a Hindi voice
    (`nadi`) with lang="hi" - the English voice `astra` cannot speak Hindi.
    (voice choice lives in voice_controls.SPEAKERS / build_rime_payload.)
  * Deepgram nova-2's `multi` mode is Spanish+English only, so it cannot handle
    Hindi. We use batch `detect_language=true` (supports Hindi) instead.
  * verified_patient stores the preferred language under "language", not
    "preferred_language".

Known limitations (disclose them): numbers / dates / MRNs are not normalised for
Hindi; canned English lines (fillers, intake questions, silence prompts) stay
English; Roman-script Hinglish detection is a keyword heuristic.
"""
import os
import re
import threading

from normalize import normalize_for_speech

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
# distinctive Romanised-Hindi words (deliberately NOT ones that are common English)
_HINGLISH = {
    "kal", "subah", "shaam", "chahiye", "mujhe", "hai", "hain", "nahi", "nahin",
    "kya", "aap", "haan", "karna", "kijiye", "mera", "meri", "mere", "bukhar",
    "dard", "dawai", "kab", "kitne", "kaise", "abhi", "aaj", "parso", "bataiye",
    "batao", "lekin", "mein", "namaste", "dhanyavaad", "shukriya", "theek",
    "kripya", "appointment",
}
_HINGLISH_REAL = _HINGLISH - {"appointment"}   # 'appointment' alone proves nothing


def multilingual_enabled():
    return os.environ.get("ENABLE_MULTILINGUAL", "false").strip().lower() == "true"


def stt_options(enabled=None):
    """Keyword args for Deepgram PrerecordedOptions. Off -> exactly the old English
    request. On -> language detection (batch audio; supports Hindi)."""
    on = multilingual_enabled() if enabled is None else enabled
    if on:
        return {"model": "nova-2", "detect_language": True, "smart_format": True}
    return {"model": "nova-2", "language": "en-US", "smart_format": True}


def code_from_deepgram(detected):
    """Deepgram's detected_language ('hi', 'en', 'en-US', ...) -> 'hi' | 'en' | None."""
    d = (detected or "").strip().lower()
    if not d:
        return None
    return "hi" if d.startswith("hi") else "en"


def code_from_preferred(preferred):
    """patients.preferred_language text ('Hindi', 'English', ...) -> 'hi' | 'en'."""
    return "hi" if (preferred or "").strip().lower() in ("hindi", "hi", "hin") else "en"


def detect_text_language(text):
    """'hi' when the text is clearly Hindi/Hinglish, else None (no evidence)."""
    t = text or ""
    if _DEVANAGARI.search(t):
        return "hi"
    words = re.findall(r"[a-z']+", t.lower())
    if sum(1 for w in words if w in _HINGLISH_REAL) >= 2:
        return "hi"
    return None


def needs_english_normalization(lang):
    """normalize.py is English-only (invariant 11)."""
    return (lang or "en").lower() == "en"


def prepare_tts_text(text, lang):
    """The text actually sent to Rime: English gets normalize_for_speech, anything
    else is passed through untouched."""
    return normalize_for_speech(text) if needs_english_normalization(lang) else text


def language_note(lang):
    """Instruction appended to the LLM context block for non-English callers."""
    if (lang or "en") == "hi":
        return ("LANGUAGE: the caller is speaking Hindi (possibly mixed with English). "
                "Reply ONLY in Hindi written in Devanagari script, in one or two short "
                "sentences. Write doctor names and numbers the way they are spoken. "
                "Tool arguments (dates YYYY-MM-DD, times HH:MM, names) stay as the tools expect.")
    return ""


class LanguageState:
    """Per-call language. Sticky: short utterances ('yes') never flip it."""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._code = "en"
            self._observed = False     # has the caller's OWN speech set it yet?

    @property
    def code(self):
        with self._lock:
            return self._code

    def tts_lang(self):
        """Language tag for Rime, or None for English (payload stays unchanged)."""
        c = self.code
        return None if c == "en" else c

    def set_default(self, preferred):
        """Use a verified patient's stored preferred language until they speak."""
        if not multilingual_enabled():
            return
        with self._lock:
            if not self._observed:
                self._code = code_from_preferred(preferred)

    def observe(self, transcript, deepgram_lang=None):
        """Update from one genuine caller turn. No-op when the flag is off."""
        if not multilingual_enabled():
            return self.code
        text_lang = detect_text_language(transcript)
        dg = code_from_deepgram(deepgram_lang)
        words = len((transcript or "").split())
        new = None
        if text_lang == "hi":
            new = "hi"
        elif dg == "hi" and words >= 3:
            new = "hi"
        elif words >= 3 and dg == "en" and text_lang is None:
            new = "en"
        with self._lock:
            if new:
                self._code = new
                self._observed = True
            return self._code


STATE = LanguageState()
