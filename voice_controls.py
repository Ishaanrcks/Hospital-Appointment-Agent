"""Caller-facing delivery controls: "say that again" (Feature 3) and
"slower / louder" (Feature 4), plus the single place the Rime request body is built.

Pure Python + numpy only (no sounddevice / torch / network) so it is unit-testable
without a microphone. agent.py imports this and calls it from _on_segment_impl.

IMPORTANT - speed direction (verified against Rime's docs, docs.rime.ai/docs/speed):
  * For the Coda model the documented speed control is `timeScaleFactor`:
        > 1.0 = SLOWER      < 1.0 = FASTER      (accepted range 0.4 - 2.5)
  * Coda also accepts `speedAlpha`, but in the OPPOSITE direction (> 1.0 = faster).
    The feature guide says "speedAlpha > 1.0 = slower" - that is wrong for Coda and
    would make "slow down" speed callers UP. So this module never sends speedAlpha.
"""
import re
import threading

import numpy as np

# ── Rime configuration (fixed; see feature guide section 1) ──────────────────
RIME_MODEL = "coda"
RIME_AUDIO_FORMAT = "pcm"
RIME_SAMPLE_RATE = 22050
# Each Coda voice serves exactly ONE language (docs.rime.ai/docs/voices-coda):
# `astra` is English-only, so Hindi must use a Hindi voice with lang="hi".
SPEAKERS = {"en": "astra", "hi": "nadi"}
DEFAULT_LANG = "en"

# ── Delivery levels ──────────────────────────────────────────────────────────
# timeScaleFactor values (index 1 == normal). Docs advise staying near 1.0.
SPEED_LEVELS = [0.85, 1.0, 1.3, 1.6]
NORMAL_SPEED_IX = 1
# playback gain levels applied to the samples (clipped, so it can never wrap)
GAIN_LEVELS = [0.7, 1.0, 1.5, 2.0]
NORMAL_GAIN_IX = 1
MAX_GAIN = GAIN_LEVELS[-1]


def build_rime_payload(text, speed=1.0, lang=None, sample_rate=RIME_SAMPLE_RATE):
    """The JSON body for one Rime TTS call.

    With the defaults (speed 1.0, English) this is IDENTICAL to the dict agent.py
    used to build inline: text/speaker/modelId/audioFormat/samplingRate. Extras
    are added only when asked for:
      * speed != 1.0  -> "timeScaleFactor" (> 1.0 slower)   [never speedAlpha]
      * non-English   -> the Hindi voice + "lang": "hi"
    """
    code = (lang or DEFAULT_LANG).lower()
    speaker = SPEAKERS.get(code, SPEAKERS[DEFAULT_LANG])
    payload = {
        "text": text,
        "speaker": speaker,
        "modelId": RIME_MODEL,
        "audioFormat": RIME_AUDIO_FORMAT,
        "samplingRate": sample_rate,
    }
    if code != DEFAULT_LANG and code in SPEAKERS:
        payload["lang"] = code
    if speed and abs(float(speed) - 1.0) > 1e-9:
        payload["timeScaleFactor"] = round(float(speed), 3)
    return payload


def apply_gain(audio, gain):
    """Scale float samples by `gain` and clip to [-1, 1] (so it can never distort
    past full scale). Returns a NEW array; the input is untouched."""
    g = max(0.0, min(float(gain), MAX_GAIN))
    arr = np.asarray(audio, dtype=np.float32)
    return np.clip(arr * g, -1.0, 1.0).astype(np.float32)


# ── Per-call delivery state ──────────────────────────────────────────────────
class DeliveryState:
    """Per-call speed / volume / last-substantive-reply. Thread-safe: it is read
    from the Rime-speaking threads and written from the segment threads."""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with getattr(self, "_lock", threading.Lock()):
            self._speed_ix = NORMAL_SPEED_IX
            self._gain_ix = NORMAL_GAIN_IX
            self._last = None            # (text, lang)

    # -- read ---------------------------------------------------------------
    @property
    def speech_speed(self):
        with self._lock:
            return SPEED_LEVELS[self._speed_ix]

    @property
    def volume_gain(self):
        with self._lock:
            return GAIN_LEVELS[self._gain_ix]

    def last_reply(self):
        with self._lock:
            return self._last

    # -- write --------------------------------------------------------------
    def remember_reply(self, text, lang=None):
        """Call with the RAW (un-normalised) text of every SUBSTANTIVE agent line
        (answers, questions, prompts) - never fillers or watchdog prompts."""
        if text and text.strip():
            with self._lock:
                self._last = (text, lang)

    def apply(self, cmd):
        with self._lock:
            if cmd.get("speed") == "slower":
                self._speed_ix = min(self._speed_ix + 1, len(SPEED_LEVELS) - 1)
            elif cmd.get("speed") == "faster":
                self._speed_ix = max(self._speed_ix - 1, 0)
            if cmd.get("volume") == "louder":
                self._gain_ix = min(self._gain_ix + 1, len(GAIN_LEVELS) - 1)
            elif cmd.get("volume") == "quieter":
                self._gain_ix = max(self._gain_ix - 1, 0)
            if cmd.get("speed") == "normal":
                self._speed_ix = NORMAL_SPEED_IX
            if cmd.get("volume") == "normal":
                self._gain_ix = NORMAL_GAIN_IX


STATE = DeliveryState()


# ── Detection ────────────────────────────────────────────────────────────────
def _clean(text):
    t = (text or "").lower().replace("\u2019", "'")
    t = re.sub(r"[^a-z0-9' ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_REPEAT_WHOLE = re.compile(
    r"^(?:(?:sorry|i'?m sorry|excuse me)\s+)?(?:pardon(?: me)?|come again|"
    r"what was that|what did you say|say again|say that again|once more|"
    r"one more time|again please|repeat please|sorry|what|huh)$")
_REPEAT_ANY = (
    re.compile(r"\b(?:can|could|would|will)\s+you\s+(?:please\s+)?(?:repeat|say)\s+"
               r"(?:that|it|this|what you said)(?:\s+again)?\b"),
    re.compile(r"^(?:please\s+)?(?:repeat|say)\s+(?:that|it|this)(?:\s+again)?"
               r"(?:\s+please)?$"),
    re.compile(r"\b(?:say|repeat)\s+(?:that|it)\s+again\b"),
    re.compile(r"\b(?:i\s+)?(?:didn'?t|did not|couldn'?t|could not|can'?t|cannot)\s+"
               r"(?:quite\s+)?(?:catch|hear|get|understand)\s+"
               r"(?:that|you|what you said|what you just said)\b"),
    re.compile(r"\b(?:repeat|say)\s+(?:the|that)\s+(?:time|number|date|name|"
               r"address|reference|mrn|doctor)\b"),
)
MAX_COMMAND_WORDS = 12     # a long narrative that merely contains a keyword is not a command


def wants_repeat(transcript):
    """True when the caller is asking the agent to say its last line again.
    Anchored on purpose: 'I need to repeat my prescription' is NOT a repeat request."""
    t = _clean(transcript)
    if not t or len(t.split()) > MAX_COMMAND_WORDS:
        return False
    if _REPEAT_WHOLE.match(t):
        return True
    return any(p.search(t) for p in _REPEAT_ANY)


_NORMAL = re.compile(r"\b(?:normal|regular|usual)\s+(?:pace|speed|volume|voice)\b|"
                     r"\bspeak\s+normally\b|\bback\s+to\s+normal\b")
# Words that may precede a bare adjective in a COMMAND ("please a little slower").
_PRE = (r"(?:(?:please|can you|could you|would you|just|a little bit|a little|a bit|even|much|more|"
        r"speak|talk|speaking|talking|go|you(?:'re| are)|it'?s|that'?s|too|so)\s+)*")
_ADJ = {"slower": ("speed", "slower"), "slowly": ("speed", "slower"),
        "faster": ("speed", "faster"), "quicker": ("speed", "faster"),
        "quickly": ("speed", "faster"), "louder": ("volume", "louder"),
        "quieter": ("volume", "quieter"), "softer": ("volume", "quieter"),
        "quietly": ("volume", "quieter"), "softly": ("volume", "quieter")}
_BARE = re.compile(r"^" + _PRE + r"(" + "|".join(_ADJ) + r")(?:\s+please)?$")
# "too X" complaints only count when they ARE the utterance
_TOO = re.compile(r"^" + _PRE + r"(fast|slow|loud|quiet|soft)$")
_TOO_MAP = {"fast": ("speed", "slower"), "slow": ("speed", "faster"),
            "loud": ("volume", "quieter"), "quiet": ("volume", "louder"),
            "soft": ("volume", "louder")}
# unambiguous command phrases that may appear inside a longer sentence
_PHRASES = (
    (re.compile(r"\bslow(?:er)?\s+down\b|\bslow\s+it\s+down\b"), ("speed", "slower")),
    (re.compile(r"\b(?:say|read|repeat)\s+(?:that|it)\s+(?:again\s+)?(?:more\s+)?(?:slowly|slower)\b|"
                r"\bagain\s+(?:more\s+)?(?:slowly|slower)\b"), ("speed", "slower")),
    (re.compile(r"\b(?:speak|talk|go)\s+(?:a\s+(?:little|bit)\s+)?(?:more\s+)?(?:slowly|slower)\b"),
     ("speed", "slower")),
    (re.compile(r"\bspeed\s+up\b"), ("speed", "faster")),
    (re.compile(r"\b(?:speak|talk|go)\s+(?:a\s+(?:little|bit)\s+)?(?:more\s+)?(?:quickly|faster)\b"),
     ("speed", "faster")),
    (re.compile(r"\bspeak\s+up\b|\bcan'?t\s+hear\s+you\b|\bturn\s+(?:it|yourself)\s+up\b|"
                r"\bvolume\s+up\b|\braise\s+your\s+voice\b"), ("volume", "louder")),
    (re.compile(r"\blower\s+your\s+voice\b|\bvolume\s+down\b|\bspeak\s+(?:more\s+)?softly\b"),
     ("volume", "quieter")),
)


def parse_delivery_command(transcript):
    """-> {'speed': 'slower'|'faster'|'normal', 'volume': 'louder'|'quieter'|'normal'}
    (either key may be absent) or None when this is not a delivery command.
    Deliberately conservative: "my father walks slower now" is a story, not a command."""
    t = _clean(transcript)
    if not t or len(t.split()) > MAX_COMMAND_WORDS:
        return None
    if _NORMAL.search(t):
        return {"speed": "normal", "volume": "normal"}
    cmd = {}
    m = _BARE.match(t)
    if m:
        k, v = _ADJ[m.group(1)]
        cmd[k] = v
    m = _TOO.match(t)
    if m:
        k, v = _TOO_MAP[m.group(1)]
        cmd[k] = v
    for rx, (k, v) in _PHRASES:
        if rx.search(t):
            cmd.setdefault(k, v)
    return cmd or None


# ── Orchestration (speaking is injected, so tests need no audio) ─────────────
NOTHING_YET = "Sorry, I haven't said anything yet. How can I help you?"
_ACKS = {
    ("speed", "slower"): "Okay, I'll speak more slowly.",
    ("speed", "faster"): "Okay, I'll speed up a little.",
    ("volume", "louder"): "Okay, I'll speak up.",
    ("volume", "quieter"): "Okay, I'll speak more quietly.",
    ("speed", "normal"): "Okay, back to my normal pace and volume.",
}


def handle_controls(transcript, state, speak, my_token):
    """If `transcript` is a repeat / delivery request: update `state`, speak via
    the injected `speak(text, my_token, lang)`, and return (text, intent, completed)
    so the caller can log the turn. Returns None when it is neither - the turn then
    continues down the normal path. Never touches an LLM.

    * repeat, or 'slower'/'louder' with something to replay -> replay the last
      substantive agent line VERBATIM (with the new speed/volume applied first);
    * otherwise a short acknowledgement spoken in the new settings.
    """
    repeat = wants_repeat(transcript)
    cmd = parse_delivery_command(transcript)
    if not repeat and not cmd:
        return None
    if cmd:
        state.apply(cmd)
    replay = repeat or (cmd or {}).get("speed") == "slower" or (cmd or {}).get("volume") == "louder"
    last = state.last_reply()
    if replay and last:
        text, lang = last
        intent = "repeat"
    elif repeat:
        text, lang, intent = NOTHING_YET, None, "repeat"
    else:
        key = next(((k, v) for k, v in (("speed", cmd.get("speed")), ("volume", cmd.get("volume")))
                    if v and (k, v) in _ACKS), None)
        if cmd.get("speed") == "normal":
            key = ("speed", "normal")
        text = _ACKS.get(key, "Okay.")
        lang, intent = None, "delivery"
    completed = speak(text, my_token, lang)
    return text, intent, bool(completed)
