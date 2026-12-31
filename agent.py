# Load .env FIRST — before any os.environ reads here or in imported modules
# (db / graph / mailer / hospital_config) and before the API clients are built.
from dotenv import load_dotenv
load_dotenv()

import sounddevice as sd
import numpy as np
import threading
import time
import torch
import os
import io
import wave
import requests
import random
import sys
import re
import difflib
import json
import uuid
from resemblyzer import VoiceEncoder, preprocess_wav
from contextlib import contextmanager, nullcontext
from openai import OpenAI
from collections import deque
from deepgram import DeepgramClient, PrerecordedOptions
from serpapi import GoogleSearch
import mock_db as mock_db_module
import db
import graph
import llm_providers
from langchain_core.messages import HumanMessage
from normalize import normalize_for_speech
from verify import (needs_verification, start_verification,
                    handle_verify_step, verify_state)
import verify as verify_module
from intake import (start_intake, handle_intake_step,
                   needs_intake, intake_state, get_intake_data)
from emergency import check_emergency, EMERGENCY_KEYWORDS
from audio_gate import required_gate_db, absolute_echo_decision
import subflow_context
import intake as intake_module
import voice_controls          # Features 3 & 4: repeat / slower / louder + Rime payload
import language_support        # Feature 8: Hindi (off unless ENABLE_MULTILINGUAL=true)
import pending_actions         # Feature 2: unconfirmed booking/cancel state
import call_followup           # Feature 9: dropped-call email
SAMPLE_RATE      = 16000
CHANNELS         = 1
FRAME_SIZE       = 480
SPEECH_THRESHOLD = 0.65
SILENCE_MS       = 1200
RIME_SAMPLE_RATE = 22050
DEMO_MODE        = os.environ.get("DEMO_MODE", "false").lower() == "true"

# ── Audio device selection ────────────────
# Hardcoded indices used to break on machines where the mic/speakers landed
# on different numbers (run check_audio_devices.py to see this machine's map).
# Default is None = let PortAudio pick the system default input/output, which
# is correct on almost every setup. Override with an integer index via env var
# only if you need a specific device.
def _audio_device(env_name):
    val = os.environ.get(env_name, "").strip()
    return int(val) if val.lstrip("-").isdigit() else None

AUDIO_INPUT_DEVICE  = _audio_device("AUDIO_INPUT_DEVICE")
AUDIO_OUTPUT_DEVICE = _audio_device("AUDIO_OUTPUT_DEVICE")

# ── Adaptive noise gate ───────────────────
# Silero VAD scores "how speech-shaped is this frame", which is a
# different question from "is this loud enough to be worth listening
# to". A quiet hum, fan noise, or distant chatter can occasionally
# score above SPEECH_THRESHOLD on shape alone even though it's near
# the room's ambient noise floor. This adds a second, independent
# requirement: a frame only counts toward starting/committing an
# interrupt if it's also clearly LOUDER than recent ambient noise, not
# just probability-shaped like speech. The floor adapts continuously
# from frames Silero confirms are non-speech, so it tracks the actual
# room instead of a guessed constant — quiet room or noisy room, same
# code. Tune via env var if a given room needs it stricter/looser.
NOISE_GATE_MARGIN_DB = float(os.environ.get("NOISE_GATE_MARGIN_DB", "4"))
NOISE_FLOOR_EMA_ALPHA = 0.05   # how fast the ambient floor estimate adapts
NOISE_FLOOR_MAX       = 0.02   # cap the floor so a loud transient (breath,
                                # mic bump, cough) can't permanently raise
                                # the bar for what counts as "loud enough"

# Before this, noise_floor started from a guessed constant (1e-3) and
# only learned the real room level live, adapting slowly (alpha=0.05)
# while the agent was already supposed to be listening for real — so
# the first several seconds of any session ran on a bad guess. This
# measures the room's ACTUAL ambient level for a few seconds at
# startup, before "Listening — speak now" ever prints, so the agent
# begins already calibrated instead of learning on the fly.
CALIBRATION_SECONDS = float(os.environ.get("CALIBRATION_SECONDS", "1.5"))
CALIBRATION_MARGIN  = 1.3   # safety margin above the measured ambient level

# Barge-in (interrupting the agent mid-answer) requires the mic to stay
# open while the speakers play, which on an open-speaker setup means the
# mic hears the agent itself. The echo detection below handles that, but
# if it's misfiring in a given room, set BARGE_IN=false to run
# half-duplex: the mic is ignored while the agent speaks, so answers
# always complete. Costs the ability to interrupt; guarantees the agent
# is never cut off by its own voice.
BARGE_IN         = os.environ.get("BARGE_IN", "true").lower() == "true"

# ── Graceful shutdown ─────────────────────
# Ctrl+C used to segfault: KeyboardInterrupt only unwinds the MAIN
# thread. vad_reader is a daemon thread, so the instant main() returns,
# Python starts tearing down the interpreter while it may still be
# mid-call into torch (VAD inference) or PortAudio — native libraries
# that don't tolerate being yanked out from under a running C call.
# That's the segfault. Fix: on interrupt, flip this flag, let the loop
# exit on its own next iteration, and join() it with a timeout before
# letting the process actually end.
shutdown_event = threading.Event()

# ── Echo / false-interrupt filtering ──────
# On open-speaker setups the mic picks up the agent's own TTS output.
# We can't run an LLM per 32ms audio frame (too slow), so filtering
# happens in layers of increasing cost:
#   1. VAD_FRAME_MS of continuous high-confidence VAD required before
#      we even commit to "the user is speaking" (kills clicks/pops/
#      single-frame echo blips) — pure signal level, ~0 cost.
#   2. Minimum word count on the STT transcript — pure string check,
#      ~0 cost.
#   3. A short DeepSeek classification call, REAL vs NOISE — only for
#      short/ambiguous transcripts that survive layers 1-2.
#
# IMPORTANT: MIN_SPEECH_MS (when we commit to an interrupt) must be >=
# SEGMENT_MIN_MS (when a finished segment is accepted instead of being
# discarded as "Too short"). If commit fired earlier than acceptance,
# a blip long enough to cross the commit line but too short to cross
# the acceptance line would interrupt the agent for NOTHING — all of
# the cost, none of the benefit. Keeping them equal closes that gap.
VAD_FRAME_MS        = (512 / SAMPLE_RATE) * 1000     # ~32ms per VAD frame
SEGMENT_MIN_MS       = 800                            # minimum total speech to accept a segment at all
MIN_SPEECH_MS       = SEGMENT_MIN_MS                  # sustained speech required to commit an interrupt
MIN_SPEECH_FRAMES   = max(1, int(MIN_SPEECH_MS / VAD_FRAME_MS))
MIN_WORDS_FOR_TRUST = 3                               # transcripts with fewer words go through the LLM gate

# ── Text-level echo cancellation ──────────
# Layers 1-3 above filter "is this noise", but real acoustic echo of
# the agent's OWN voice is not noise — it's clean, well-formed speech
# transcribed perfectly, just not from the user. No content-only
# classifier (LLM or otherwise) can tell "I'm sorry, I didn't" apart
# from real user speech in isolation — it's grammatical either way.
# The fix mirrors what real acoustic echo cancellers do at the audio
# level: compare the mic signal against a REFERENCE of what was just
# played, and cancel the part that matches. We do this at the text
# layer instead, since we already know exactly what text we sent to
# Rime — if an incoming transcript is a close match to what the agent
# itself said in the last few seconds, it's an echo, not a real turn.
RECENT_SPEECH_WINDOW_S = 12     # how long a spoken phrase stays "recent" for echo matching
ECHO_MATCH_RATIO       = 0.6    # fraction of the transcript that must overlap recent agent speech to call it an echo

recent_agent_speech  = deque()   # (timestamp, normalized_text) entries
recent_speech_lock   = threading.Lock()

def _normalize_for_match(text):
    return re.sub(r'[^a-z0-9 ]', '', text.lower()).strip()

def record_agent_speech(text):
    """Call this with any text right before/as it's sent to Rime, so we
    have a reference to check incoming transcripts against."""
    norm = _normalize_for_match(text)
    if not norm:
        return
    with recent_speech_lock:
        recent_agent_speech.append((time.time(), norm))
        cutoff = time.time() - RECENT_SPEECH_WINDOW_S
        while recent_agent_speech and recent_agent_speech[0][0] < cutoff:
            recent_agent_speech.popleft()

def _get_recent_spoken_text():
    cutoff = time.time() - RECENT_SPEECH_WINDOW_S
    with recent_speech_lock:
        return " ".join(t for ts, t in recent_agent_speech if ts >= cutoff)

def is_echo_of_agent(transcript):
    """True if `transcript` looks like it's an echo of what the agent
    itself recently said, rather than genuine user speech.

    Matches at the WORD level, not character level. Character-level
    diffing broke silently once recent_agent_speech grew past ~200
    chars: difflib.SequenceMatcher's autojunk=True (the default) starts
    treating very-frequent characters — like the space ' ' in any
    normal sentence — as "junk" and excludes them from matches, which
    fragments a genuine multi-word match into disconnected pieces at
    every word boundary. Word-level tokens don't hit that threshold
    nearly as easily, and it's the more semantically correct unit to
    diff on anyway. autojunk is also explicitly disabled as a second
    safety net.
    """
    t_norm = _normalize_for_match(transcript)
    if not t_norm:
        return False
    recent = _get_recent_spoken_text()
    if not recent:
        return False
    t_words      = t_norm.split()
    recent_words = recent.split()
    if not t_words:
        return False
    matcher = difflib.SequenceMatcher(None, t_words, recent_words, autojunk=False)
    match   = matcher.find_longest_match(0, len(t_words), 0, len(recent_words))
    overlap_ratio = match.size / len(t_words)
    print(f"  [ECHO?]  heard: \"{t_norm}\"")
    print(f"  [ECHO?]  agent recently said: \"{recent}\"")
    print(f"  [ECHO?]  word overlap: {match.size}/{len(t_words)} = "
          f"{overlap_ratio:.2f} (need >= {ECHO_MATCH_RATIO})")
    return overlap_ratio >= ECHO_MATCH_RATIO

# ── Voice-print echo detection ────────────
# The text-match check above only catches echo whose STT transcript
# closely matches agent text. It misses garbled/partial transcriptions
# of the echo, and it can't run before STT (wasting a Deepgram call on
# audio we're about to throw away anyway). This checks the actual
# AUDIO's voice fingerprint against a rolling profile of the agent's
# own recent TTS output — content-independent, and runs before STT.
VOICE_PROFILE_SIZE    = 5      # how many recent agent-speech embeddings to keep as reference
VOICE_MIN_AUDIO_S     = 0.4    # resemblyzer needs a minimum amount of audio to embed reliably

# Two thresholds, because there are two reference domains:
#   - TTS-domain refs come from the CLEAN audio we sent to the speakers
#     (22kHz, no room, no mic). Echo coming back through speaker → room
#     → 16kHz mic is heavily degraded, so even a true self-echo only
#     scores ~0.70-0.75 against these. Hence the looser threshold.
#   - MIC-domain refs are embeddings of audio actually captured by the
#     mic that we later CONFIRMED was echo (via the text match). Those
#     live in the same acoustic domain as new mic input, so a genuine
#     match scores much higher and we can demand a stricter score.
VOICE_MATCH_THRESHOLD_TTS = float(os.environ.get("VOICE_MATCH_THRESHOLD_TTS", "0.68"))   # vs. clean TTS reference (cross-domain, degraded)
VOICE_MATCH_THRESHOLD_MIC = float(os.environ.get("VOICE_MATCH_THRESHOLD_MIC", "0.80"))   # vs. mic-captured echo reference (same-domain)

# ISSUE 2 — bias borderline cases toward ECHO before any real user speech has
# been captured (start of call). A near-threshold match in that window is far
# more likely to be the agent's own echo than a genuine first user turn, so a
# match within VOICE_EARLY_ECHO_BAND *below* either threshold is called echo.
# On OPEN SPEAKERS this is a deliberate tradeoff (a clearly-different real first
# word still beats the band); HEADPHONES remove the echo entirely so it's moot.
VOICE_EARLY_ECHO_BIAS = os.environ.get("VOICE_EARLY_ECHO_BIAS", "true").lower() == "true"
VOICE_EARLY_ECHO_BAND = float(os.environ.get("VOICE_EARLY_ECHO_BAND", "0.06"))

agent_voice_profile = deque(maxlen=VOICE_PROFILE_SIZE)   # embeddings of clean TTS output
agent_echo_profile  = deque(maxlen=VOICE_PROFILE_SIZE)   # embeddings of confirmed mic-captured echo
user_voice_profile  = deque(maxlen=VOICE_PROFILE_SIZE)   # embeddings of confirmed real user speech
voice_profile_lock  = threading.Lock()

# A single fixed cosine-similarity cutoff is fragile: real echo of the
# SAME sentence scored anywhere from 0.66 to 0.76 in testing, straddling
# any one threshold you pick — identical audio randomly lands on either
# side of the line. Once we have samples of BOTH the agent's voice and
# the real user's voice, we can ask a relative question instead — "is
# this closer to the agent cluster or the user cluster?" — which is far
# more stable than an absolute number, because it self-corrects for
# this specific room/mic/speaker instead of relying on a guessed
# constant. RELATIVE_MARGIN is how much closer one cluster must be
# before we trust the comparison; too close a call falls back to the
# absolute thresholds instead of guessing.
RELATIVE_MARGIN = 0.03

def _embed(audio_np, samplerate):
    """Embed audio, or return None if too short / on error."""
    if len(audio_np) < samplerate * VOICE_MIN_AUDIO_S:
        return None
    wav = preprocess_wav(audio_np, source_sr=samplerate)
    if len(wav) < 16000 * VOICE_MIN_AUDIO_S:
        return None
    return voice_encoder.embed_utterance(wav)

def update_agent_voice_profile(audio_np, samplerate):
    """Add an embedding of audio the agent just played to the rolling
    TTS-domain reference profile. Call this whenever the agent speaks."""
    try:
        embedding = _embed(audio_np, samplerate)
        if embedding is None:
            return
        with voice_profile_lock:
            agent_voice_profile.append(embedding)
    except Exception as e:
        print(f"  [VOICE] Profile update error: {e}")

def learn_echo_sample(audio_np, samplerate=SAMPLE_RATE):
    """Register mic-captured audio that we've CONFIRMED (by text match)
    was the agent's own echo. These same-domain references make future
    voice checks far more reliable than the clean-TTS ones alone —
    the system self-calibrates to this room/mic/speaker setup."""
    try:
        embedding = _embed(audio_np, samplerate)
        if embedding is None:
            return
        with voice_profile_lock:
            agent_echo_profile.append(embedding)
        print(f"  [VOICE] Learned echo sample (mic-domain refs: {len(agent_echo_profile)})")
    except Exception as e:
        print(f"  [VOICE] Echo learn error: {e}")

def learn_user_sample(audio_np, samplerate=SAMPLE_RATE):
    """Register mic-captured audio that's been CONFIRMED as genuine user
    speech (passed every echo check and is about to be acted on). Builds
    the other half of the two-cluster comparison in classify_voice()."""
    try:
        embedding = _embed(audio_np, samplerate)
        if embedding is None:
            return
        with voice_profile_lock:
            user_voice_profile.append(embedding)
        print(f"  [VOICE] Learned user sample (user refs: {len(user_voice_profile)})")
    except Exception as e:
        print(f"  [VOICE] User learn error: {e}")

def is_echo_by_voice(audio_np, samplerate=SAMPLE_RATE):
    """True if audio_np's voice is the agent's own voice, not a real
    (different) human speaker. Content-independent — works even if STT
    would have garbled the transcript.

    Two strategies, used in order:
    1. RELATIVE (preferred): once we have samples of both the agent's
       voice AND the real user's voice, compare which cluster this
       clip is closer to. Self-calibrating to this room/mic/speaker,
       and not sensitive to picking "the right" absolute number.
    2. ABSOLUTE (fallback): early in a session, before a user profile
       exists yet, fall back to fixed thresholds against the agent's
       profile alone.
    """
    with voice_profile_lock:
        tts_refs  = list(agent_voice_profile)
        mic_refs  = list(agent_echo_profile)
        user_refs = list(user_voice_profile)
    if not tts_refs and not mic_refs:
        return False   # agent hasn't spoken yet — nothing to compare against
    try:
        embedding = _embed(audio_np, samplerate)
        if embedding is None:
            return False
    except Exception as e:
        print(f"  [VOICE] Embed error: {e} — skipping voice check")
        return False

    def _best(refs):
        if not refs:
            return 0.0
        return max(
            float(np.dot(embedding, ref) /
                  (np.linalg.norm(embedding) * np.linalg.norm(ref) + 1e-8))
            for ref in refs
        )

    best_tts   = _best(tts_refs)
    best_mic   = _best(mic_refs)
    best_agent = max(best_tts, best_mic)
    best_user  = _best(user_refs)

    if user_refs and abs(best_agent - best_user) >= RELATIVE_MARGIN:
        is_echo = best_agent > best_user
        print(f"  [VOICE] agent={best_agent:.2f} user={best_user:.2f} "
              f"(relative) → {'ECHO' if is_echo else 'user'}")
        return is_echo

    # Fallback: no user profile yet, or the two clusters are too close
    # to trust a relative call — use the absolute thresholds, with the
    # early-call ECHO bias (ISSUE 2) when there's no user profile yet.
    is_echo, early = absolute_echo_decision(
        best_tts, best_mic, bool(user_refs),
        tts_thr=VOICE_MATCH_THRESHOLD_TTS, mic_thr=VOICE_MATCH_THRESHOLD_MIC,
        early_band=VOICE_EARLY_ECHO_BAND, early_bias=VOICE_EARLY_ECHO_BIAS)
    why = ("no user profile" if not user_refs else "too close to call")
    if early:
        why += f", early-bias within {VOICE_EARLY_ECHO_BAND:.2f}"
    print(f"  [VOICE] tts={best_tts:.2f}/{VOICE_MATCH_THRESHOLD_TTS} "
          f"mic={best_mic:.2f}/{VOICE_MATCH_THRESHOLD_MIC} "
          f"user={best_user:.2f} (absolute, {why}) "
          f"→ {'ECHO' if is_echo else 'user'}")
    return is_echo

# ── Suppress PortAudio stderr ─────────────────
@contextmanager
def suppress_portaudio_errors():
    """Suppress PortAudio C library errors (PaMacCore)"""
    stderr_fileno = sys.stderr.fileno()
    saved_stderr = os.dup(stderr_fileno)
    try:
        null_fd = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null_fd, stderr_fileno)
        os.close(null_fd)
        yield
    finally:
        os.dup2(saved_stderr, stderr_fileno)
        os.close(saved_stderr)

# ── API clients ───────────────────────────
dg_client = DeepgramClient(os.environ.get("DEEPGRAM_API_KEY"))

# `deepseek_client` + `_session_llm_model` back the three direct LLM calls
# below (the echo/noise classifier, the call summary, and the memory
# profile). They default to the host's own DeepSeek key, exactly as before;
# configure_llm() (called from run_session when the web front end passes a
# visitor-supplied key) repoints them at that visitor's own provider for the
# duration of that one call, and clear_llm() puts them back. Terminal mode
# never calls either, so nothing changes there.
deepseek_client = OpenAI(
    api_key  = os.environ.get("DEEPSEEK_API_KEY"),
    base_url = "https://api.deepseek.com"
)
_session_llm_model = "deepseek-chat"
RIME_API_KEY = os.environ.get("RIME_API_KEY")
RIME_URL     = "https://users.rime.ai/v1/rime-tts"
SERPAPI_KEY  = os.environ.get("SERPAPI_KEY")


def configure_llm(provider, api_key, model=None):
    """Point this process's direct LLM calls at a visitor-supplied provider
    key for the current call only. Never written to disk or logged."""
    global deepseek_client, _session_llm_model
    base_url, resolved_model = llm_providers.resolve(provider, model)
    deepseek_client = OpenAI(api_key=api_key, base_url=base_url)
    _session_llm_model = resolved_model


def clear_llm():
    """Drop any visitor-supplied key and go back to the host's own
    DEEPSEEK_API_KEY (terminal mode / no key supplied for this call)."""
    global deepseek_client, _session_llm_model
    deepseek_client = OpenAI(
        api_key  = os.environ.get("DEEPSEEK_API_KEY"),
        base_url = "https://api.deepseek.com"
    )
    _session_llm_model = "deepseek-chat"


def current_llm_model():
    return _session_llm_model

# ── Interrupt state ───────────────────────
generation_token = 0
is_speaking      = False
speak_lock       = threading.Lock()

# Let mock_db's check_availability read the LIVE generation_token while it
# polls during its delay, so its own interruption fence actually works
# (previously it compared two frozen copies of the same int, which could never
# differ). The lambda reads the module global by reference, so it is always
# current, and is only ever called from inside check_availability's delay loop.
mock_db_module.set_token_source(lambda: generation_token)

# ── Silence / re-engagement watchdog ─────
# When it's the caller's turn and we've heard nothing accepted for a
# while, the caller may just be quiet — or they may be speaking too
# softly for the noise gate to register. The watchdog does two things
# after SILENCE_PROMPT_AFTER_S of dead air on the caller's turn:
#   1. loosens the noise gate (gate_margin_db) so a quiet caller is more
#      likely to cross the "loud enough to be speech" bar, and
#   2. speaks a short "are you still there?" line to check the line.
# It restores the gate the moment genuine caller speech comes back.
SILENCE_PROMPT_AFTER_S = float(os.environ.get("SILENCE_PROMPT_AFTER_S", "12"))
MAX_SILENCE_PROMPTS    = int(os.environ.get("MAX_SILENCE_PROMPTS", "2"))
SILENCE_GATE_RELAX_DB  = float(os.environ.get("SILENCE_GATE_RELAX_DB", "2"))
SILENCE_PROMPTS = [
    "Sorry, are you still there?",
    "I can't hear you — are you still on the line?",
]

# ── Max call duration safety cap ──────────
# A single call has no natural upper bound otherwise — a stuck caller, a
# chatty one, or a bug could hold the line (and, on a real phone deployment,
# rack up telephony cost) indefinitely. A short warning line at
# MAX_CALL_WARNING_S before the limit avoids an abrupt cutoff; the wrap-up
# itself only fires when the line is idle (never mid-turn or mid-emergency).
MAX_CALL_DURATION_S = float(os.environ.get("MAX_CALL_DURATION_S", "900"))   # 15 min
MAX_CALL_WARNING_S  = float(os.environ.get("MAX_CALL_WARNING_S", "150"))   # heads-up lead time (2-3 min)

last_user_ts     = time.time()   # last time genuine caller speech was heard
last_agent_ts    = time.time()   # last time the agent finished speaking
processing_lock  = threading.Lock()
active_processing = 0            # >0 while a segment is being processed

def note_user_activity():
    global last_user_ts
    last_user_ts = time.time()

def note_agent_activity():
    global last_agent_ts
    last_agent_ts = time.time()

# ── Conversation-closing detection ───────
# On a clear "goodbye / that's all" turn, skip the filler — a filler
# before a one-line sign-off just sounds like stalling.
FAREWELL_HINTS = [
    "bye", "goodbye", "good bye", "see you", "that's all", "thats all",
    "that's it", "thats it", "nothing else", "that will be all",
    "that would be all", "have a good", "take care",
]

def is_closing(transcript):
    t = transcript.lower()
    return any(h in t for h in FAREWELL_HINTS)

# ── "End the call" detection ─────────────
# A clearer, word-boundary check: when the caller signs off, the agent says
# one goodbye line and then SHUTS DOWN (same path as Ctrl+C).
END_CALL_PHRASES = [
    "bye", "goodbye", "good bye", "bye bye", "byebye", "cheers bye", "bye then",
    "that's all", "thats all", "that is all", "that's it", "thats it",
    "that's everything", "thats everything", "nothing else",
    "that will be all", "that would be all", "no that's all", "no thats all",
    "i'm done", "im done", "we're done", "were done", "all done", "we are done",
    "hang up", "hang up now", "you can hang up", "you can hang up now",
    "end the call", "end call", "please hang up",
    "see you", "see ya",
]

# trailing politeness/filler that shouldn't stop a sign-off from matching
_END_TAIL = re.compile(
    r"(?:\s+(?:for now|for today|for the day|right now|then|now|"
    r"thanks|thank you|thankyou|please|ok|okay|alright|cheers|"
    r"i think|i guess|i suppose))+$")

def wants_to_end_call(transcript):
    """True when the caller clearly wants to finish the call.

    Fires when the utterance IS a sign-off, ENDS with one (ignoring trailing
    politeness like "for now" / "thanks"), or is a short (<=4 word) turn
    containing one — so "book an appointment" and a name that happens to
    contain 'bye' do not trigger it.
    """
    base = re.sub(r"[^a-z0-9' ]", " ", (transcript or "").lower())
    base = re.sub(r"\s+", " ", base).strip()
    if not base:
        return False
    trimmed = _END_TAIL.sub("", base).strip()
    for cand in (base, trimmed):
        if not cand:
            continue
        short = len(cand.split()) <= 4
        for p in END_CALL_PHRASES:
            if cand == p or cand.endswith(" " + p):
                return True
            if short and (" " + p + " ") in (" " + cand + " "):
                return True
    return False

def _looks_emergency(transcript):
    tl = (transcript or "").lower()
    return any(k in tl for lvl in (1, 2) for k in EMERGENCY_KEYWORDS[lvl])

# NOTE: LLM replies used to be split into sentences and sent to Rime as
# separate TTS calls, streamed via a queue as they arrived — lower
# time-to-first-audio, but each sentence got its own prosody/intonation
# reset, which is what made the voice sound stitched-together instead
# of one continuous utterance. Now the full reply is sent to Rime as a
# single call (see on_segment) once the LLM finishes generating —
# slightly more latency before speech starts, but natural-sounding
# start to finish. The queue/player-thread machinery this replaced is
# gone; rime_speak_raw() is called directly wherever text is spoken.

# ── Filler phrases ────────────────────────
FILLER_THINKING = [
    "Let me think about that.",
    "One moment.",
    "Give me a second.",
    "Sure, let me check.",
]

FILLER_SEARCHING = [
    "Let me look that up for you.",
    "Searching for that now.",
    "Give me a moment, I'll find that.",
    "On it, searching the web.",
]

FILLER_SCHEDULING = [
    "Let me pull up the schedule for you.",
    "One moment while I check the calendar.",
    "Let me look at what's available.",
    "Checking the appointment slots now.",
]

# Same doctor names get_llm_response() matches against (kept as its own
# module-level list here; get_llm_response still has its own inline copy).
DOCTORS = ["Dr. Patel", "Dr. Rao", "Dr. Singh", "Dr. Mehta"]

def choose_filler(transcript):
    """Pick a filler line based on what the user asked for. Scheduling
    requests naming a known doctor get a doctor-specific line; everything
    else falls back to the matching random list."""
    if needs_scheduling(transcript):
        t = transcript.lower()
        doctor = next((d for d in DOCTORS if d.lower() in t), None)
        if doctor:
            return f"Let me check {doctor}'s calendar for you."
        return random.choice(FILLER_SCHEDULING)
    if graph.web_search_enabled() and needs_search(transcript):
        return random.choice(FILLER_SEARCHING)
    return random.choice(FILLER_THINKING)

# ── Load Silero VAD ───────────────────────
print("Loading Silero VAD...")
vad_model, _ = torch.hub.load(
    repo_or_dir  = 'snakers4/silero-vad',
    model        = 'silero_vad',
    force_reload = False,
    trust_repo   = True
)
print("Silero VAD ready.")

# ── Load speaker-verification model ───────
# Used to tell the agent's own echoed voice apart from a real user by
# VOICE (acoustic fingerprint), not by content — see is_echo_by_voice()
# below. Downloads its pretrained weights on first run, same as Silero.
print("Loading speaker verification model...")
voice_encoder = VoiceEncoder()
print("Speaker verification model ready.")

# ── Ring Buffer ───────────────────────────
class RingBuffer:
    def __init__(self, capacity=32000):
        self.buf  = deque(maxlen=capacity)
        self.lock = threading.Lock()
    def push(self, chunk):
        with self.lock:
            self.buf.extend(chunk.tolist())
    def read(self, n):
        with self.lock:
            if len(self.buf) < n:
                return None
            return np.array(
                [self.buf.popleft() for _ in range(n)],
                dtype=np.float32
            )

ring = RingBuffer()
print("Ring buffer ready.")

# ── Conversation history ──────────────────
conversation_history = []
SYSTEM_PROMPT = """You are a helpful voice assistant with web search.
Keep responses SHORT — 1 to 2 sentences maximum.
Never use bullet points, markdown, or lists.
Speak naturally and conversationally.
When you receive search results, summarise in one natural sentence."""

# ── Conversation history cap ──────────────
# conversation_history is appended from overlapping on_segment threads, so a
# lock guards both the append and the snapshot below. Only the last
# MAX_HISTORY_MESSAGES entries are sent to the LLM (was previously the whole
# ever-growing list). Reset per call in the main block.
MAX_HISTORY_MESSAGES = int(os.environ.get("MAX_HISTORY_MESSAGES", "10"))
# Absolute ceiling on the per-call history list (protects a marathon call from
# unbounded growth; the list is still cleared at the start of every call).
CONVERSATION_HARD_CAP = int(os.environ.get("CONVERSATION_HARD_CAP", "120"))
history_lock = threading.Lock()

# ── Call session + turn logging state ─────
# All per-turn logging is fire-and-forget via db.log_turn (a dict dropped on a
# queue drained by a single writer thread — see db.py), so SQLite I/O never
# blocks the audio loop, VAD, or LLM/TTS streaming.
call_id = None                 # UUID set at startup via db.start_call()
segment_end_time = None        # when VAD finalised the caller segment (TTFB start)
last_latency_ms = None         # computed on first audio chunk out (TTFB)
pending_interrupt_flag = False # set when a segment barges in over the agent


def _note_first_audio():
    """Record time-to-first-byte: caller silence -> first audio chunk fed to output."""
    global segment_end_time, last_latency_ms
    if segment_end_time is not None:
        last_latency_ms = int((time.time() - segment_end_time) * 1000)
        segment_end_time = None

# ── Memory context injection ──────────────
call_context_text = ""   # rebuilt at call start and again on verification


def refresh_call_context():
    """Rebuild the caller-memory block from the DB (empty until the caller verifies)."""
    global call_context_text
    pid = (verify_module.verified_patient.get("patient_id")
           if verify_module.verified_patient else None)
    if pid:
        language_support.STATE.set_default(verify_module.verified_patient.get("language"))
        ctx = db.get_call_context(patient_id=pid)
        call_context_text = (ctx.get("context_text", "") if ctx.get("ok") else "")
    else:
        call_context_text = ("Caller is not yet verified. Do not share any "
                             "medical information until identity is confirmed "
                             "by full name and date of birth.")

# ── numpy → WAV bytes ─────────────────────
def numpy_to_wav_bytes(audio_np):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        pcm = (audio_np * 32767).astype(np.int16)
        wf.writeframes(pcm.tobytes())
    buf.seek(0)
    return buf.read()

# ── Chunked, self-interrupting playback ───
# Plays audio in small blocks through a manually-owned OutputStream,
# re-checking generation_token between blocks. The SAME thread that
# opens the stream also closes it — no cross-thread PortAudio calls,
# which is what was causing the "PaMacCore (AUHAL) err=-50" errors
# when interrupt_rime() used to call sd.stop() from another thread.
PLAYBACK_BLOCK = 1024

# macOS CoreAudio needs a brief moment to finish tearing down the previous
# AudioUnit before a new one can claim the same device. Reopening the output
# stream too soon after closing it is what throws the
# "PaMacCore (AUHAL) ... Illegal Operation" / "-10851 Invalid Property Value"
# errors — and easier barge-in means more rapid interrupt -> close -> reopen
# cycles, so this became more visible once interruptions got more sensitive.
# speak_lock already guarantees only one stream is ever open at a time; this
# just adds the OS a moment to actually finish releasing it. Only the
# REMAINING time is ever waited, so a normal turn (which already has gaps
# from thinking/filler pauses) pays nothing.
AUDIO_STREAM_SETTLE_S = float(os.environ.get("AUDIO_STREAM_SETTLE_MS", "60")) / 1000.0
_last_stream_close_ts = 0.0

# ── Play at the device's OWN sample rate, never the device's ──────────────
# Rime renders at RIME_SAMPLE_RATE (22050 Hz). Opening a stream at a rate
# OTHER than the physical device's native rate forces CoreAudio to
# reconfigure the hardware's nominal sample rate on every single utterance —
# and that per-utterance rate switch, not just rapid reopening, is what
# throws "PaMacCore (AUHAL) ... Illegal Operation" / "-10851 Invalid
# Property Value". Bluetooth speakers (AirPods, JBL, etc.) are far worse at
# this than built-in speakers, because the Bluetooth audio codec is often
# locked to one rate (commonly 44100 Hz) and can't silently retune per call.
# Fix: detect the device's native rate once, resample Rime's audio to it in
# Python (numpy only, no new dependency), and always open the stream at the
# device's OWN rate so CoreAudio is never asked to switch it.
_output_native_rate = None

def _device_native_rate(device):
    """The physical output device's own sample rate, or None if unknown."""
    try:
        idx = device if device is not None else sd.default.device[1]
        return float(sd.query_devices(idx)["default_samplerate"])
    except Exception:
        return None

def _resample_linear(audio_np, src_rate, dst_rate):
    """Dependency-free resample (numpy only) — fine quality for speech."""
    if not src_rate or not dst_rate or src_rate == dst_rate or len(audio_np) == 0:
        return audio_np
    duration = len(audio_np) / src_rate
    dst_n = max(1, int(round(duration * dst_rate)))
    src_x = np.linspace(0.0, duration, num=len(audio_np), endpoint=False)
    dst_x = np.linspace(0.0, duration, num=dst_n, endpoint=False)
    return np.interp(dst_x, src_x, audio_np).astype(np.float32)

def _open_output_stream(samplerate, device):
    """Construct the OutputStream, retrying once after a brief pause — some
    macOS AUHAL property races are transient and clear on a quick retry."""
    try:
        return sd.OutputStream(samplerate=samplerate, channels=1, dtype="float32", device=device)
    except Exception:
        time.sleep(0.05)
        return sd.OutputStream(samplerate=samplerate, channels=1, dtype="float32", device=device)

# ── Pluggable audio OUTPUT seam ───────────
# Default None → audio plays on the LOCAL speaker via sounddevice, exactly as
# before. When an external driver (the web server) sets this hook,
# play_interruptible hands each PCM chunk to the hook INSTEAD of opening a
# local OutputStream — the generation_token fence between chunks is identical,
# so barge-in / interrupt behaviour is unchanged. Contract:
#   hook(block_float32, samplerate, my_token) -> optional bool
# Returning False means the sink is gone (treated as an interruption). On
# interruption the hook is called once more with block=None so the sink can
# flush its buffer (e.g. send {"type":"stop_audio"} to the browser).
_output_hook = None

def set_output_hook(hook):
    """Install (or clear, with None) the external audio-output sink."""
    global _output_hook
    _output_hook = hook

def play_interruptible(audio_np, samplerate, my_token, device=None):
    """Play audio_np in chunks; stop cleanly (same thread) if my_token
    goes stale. Returns True if playback finished, False if interrupted
    or on error."""
    global _last_stream_close_ts, _output_native_rate
    if device is None:
        device = AUDIO_OUTPUT_DEVICE
    # Update the voice-print reference in the background so it never
    # delays playback start. Uses the ORIGINAL Rime audio/rate — unaffected
    # by the device resample below.
    threading.Thread(
        target = update_agent_voice_profile,
        args   = (audio_np, samplerate),
        daemon = True
    ).start()
    # ── External-driver path: stream chunks to the hook, NOT the speaker ──
    # Same token fence between chunks as the local path below (identical
    # barge-in behaviour); no local OutputStream / device resample is used
    # because the browser plays the Rime rate (22050) directly.
    hook = _output_hook
    if hook is not None:
        _gain = voice_controls.STATE.volume_gain      # Feature 4 (1.0 = no-op)
        play_audio = (audio_np if _gain == 1.0
                      else voice_controls.apply_gain(audio_np, _gain))
        interrupted = False
        for start in range(0, len(play_audio), PLAYBACK_BLOCK):
            if generation_token != my_token:
                interrupted = True
                break
            if start == 0:
                _note_first_audio()
            block = play_audio[start:start + PLAYBACK_BLOCK]
            try:
                cont = hook(block, samplerate, my_token)
            except Exception:
                interrupted = True
                break
            if cont is False:
                interrupted = True
                break
        if interrupted:
            try:
                hook(None, samplerate, my_token)   # flush: sink sends stop_audio
            except Exception:
                pass
        return (not interrupted) and generation_token == my_token
    try:
        with suppress_portaudio_errors():
            wait = AUDIO_STREAM_SETTLE_S - (time.time() - _last_stream_close_ts)
            if wait > 0:
                time.sleep(wait)
            if _output_native_rate is None:
                _output_native_rate = _device_native_rate(device) or samplerate
            play_rate  = _output_native_rate
            play_audio = (audio_np if play_rate == samplerate
                         else _resample_linear(audio_np, samplerate, play_rate))
            _gain = voice_controls.STATE.volume_gain      # Feature 4 (1.0 = no-op)
            if _gain != 1.0:
                play_audio = voice_controls.apply_gain(play_audio, _gain)
            stream = _open_output_stream(play_rate, device)
            interrupted = False
            with stream:
                for start in range(0, len(play_audio), PLAYBACK_BLOCK):
                    if generation_token != my_token:
                        interrupted = True
                        break
                    if start == 0:
                        _note_first_audio()
                    block = play_audio[start:start + PLAYBACK_BLOCK]
                    stream.write(block)
            # Stamped inside the still-suppressed window, right after close,
            # so any delayed/async CoreAudio teardown chatter is swallowed
            # and the next open's cooldown clock starts from an accurate time.
            _last_stream_close_ts = time.time()
        return (not interrupted) and generation_token == my_token
    except Exception:
        _last_stream_close_ts = time.time()
        return False

# ── Interrupt guard ───────────────────────
emergency_active = False

def interrupt_rime():
    global generation_token, is_speaking
    if emergency_active:
        return   # never interrupt emergency response
    if is_speaking:
        print("\n  [INTERRUPT] User spoke — stopping Rime")
        # NOTE: We deliberately do NOT call sd.stop()/sd.abort() here.
        # This function runs on the vad_reader thread, while playback
        # runs (and blocks) on a different thread inside rime_speak_raw.
        # Calling PortAudio stop/abort on a stream from a thread other
        # than the one that owns it is what triggers the macOS
        # "PaMacCore (AUHAL) err=-50" crash in CoreAudio. Instead we just
        # bump generation_token — rime_speak_raw plays audio in small
        # chunks and checks this token itself, in its own thread, and
        # closes its own stream cleanly when it goes stale.
        is_speaking = False
    generation_token += 1
    print(f"  [TOKEN] New generation: {generation_token}")

# ── Core Rime TTS call — raw ──────────────
def rime_speak_raw(text, my_token, lang=None):
    """Speak text via Rime. Returns True if completed, False if interrupted.
    `lang` is None (English, the default) or a language code such as 'hi'; only
    LLM replies pass it. normalize.py is English-only, so it is skipped otherwise."""
    global is_speaking
    if generation_token != my_token:
        return False
    text = language_support.prepare_tts_text(text, lang)
    print(f"  [NORM] \"{text}\"") #To be removed later
    record_agent_speech(text)
    try:
        resp = requests.post(
            RIME_URL,
            headers = {
                "Authorization" : f"Bearer {RIME_API_KEY}",
                "Content-Type"  : "application/json",
                "Accept"        : "audio/pcm"
            },
            # coda / astra / pcm / 22050 by default; timeScaleFactor only when the
            # caller asked for a slower pace; a Hindi voice + lang only for Hindi.
            json = voice_controls.build_rime_payload(
                text, voice_controls.STATE.speech_speed, lang, RIME_SAMPLE_RATE)
        )
        if resp.status_code != 200:
            print(f"  [RIME] Error {resp.status_code}: {resp.text}")
            return False
        if generation_token != my_token:
            return False
        audio_np = (
            np.frombuffer(resp.content, dtype=np.int16)
            .astype(np.float32) / 32768.0
        )
        is_speaking = True
        with speak_lock:
            completed = play_interruptible(audio_np, RIME_SAMPLE_RATE, my_token)
        is_speaking = False
        # Agent just finished talking — the silence watchdog measures the
        # caller's response gap from this moment.
        note_agent_activity()
        return completed and generation_token == my_token
    except Exception as e:
        is_speaking = False
        print(f"  [RIME] Error: {e}")
        return False

def _speak_for_controls(text, token, lang=None):
    return rime_speak_raw(text, token, lang=lang)


def _speak_logged_line(text, token, intent, remember=False):
    """Speak a line that is NOT an LLM answer (greeting, watchdog prompt, ...) and
    log it as an agent turn so inspect_call.py can show what the caller heard."""
    if remember:
        voice_controls.STATE.remember_reply(text)
    done = rime_speak_raw(text, token)
    _log_agent_turn(text, intent=intent, was_interrupted=not done)
    return done


# ── Speak filler while processing ────────
def speak_filler(phrases, my_token):
    """Speak a random filler phrase in a background thread."""
    phrase = random.choice(phrases)
    print(f"  [FILLER] \"{phrase}\"")
    threading.Thread(
        target = rime_speak_raw,
        args   = (phrase, my_token),
        daemon = True
    ).start()
def needs_scheduling(transcript):
    keywords = [
        "book", "appointment", "schedule", "doctor",
        "available", "slot", "visit", "cancel",
        "reschedule", "dr.", "tomorrow", "next week"
    ]
    t = transcript.lower()
    return any(kw in t for kw in keywords)
# ── Web search ────────────────────────────
def needs_search(transcript):
    keywords = [
        "who is", "what is", "when did", "where is",
        "how much", "price of", "latest", "current",
        "today", "news", "score", "weather", "stock",
        "prime minister", "president", "ceo", "founder",
        "when was", "how many", "what happened"
    ]
    t = transcript.lower()
    return any(kw in t for kw in keywords)

def web_search(query, my_token):
    print(f"  [SEARCH] Searching: \"{query}\"")
    if not SERPAPI_KEY:
        print("  [SEARCH] SERPAPI_KEY is not set in this process's "
              "environment — check it's exported in the SAME terminal "
              "you launched agent.py from.")
        return "Web search is not configured right now."
    if DEMO_MODE:
        print(f"  [SEARCH] Demo delay 3s — interrupt me now!")
        for _ in range(30):
            time.sleep(0.1)
            if generation_token != my_token:
                print("  [FENCE] Search cancelled — interrupted")
                return None
    try:
        results = GoogleSearch({
            "q"      : query,
            "api_key": SERPAPI_KEY,
            "num"    : 3
        }).get_dict()
        # SerpApi returns an error *inside the dict*, not a raised
        # exception — a bad/expired key or exhausted quota silently
        # fell through to "No results found." with zero diagnostic
        # output before this check existed.
        if "error" in results:
            print(f"  [SEARCH] SerpApi error: {results['error']}")
            return "Search failed."
        snippets = [
            r.get("snippet", "")
            for r in results.get("organic_results", [])[:3]
            if r.get("snippet")
        ]
        if snippets:
            print(f"  [SEARCH] Got results.")
            return " ".join(snippets)
        return "No results found."
    except Exception as e:
        print(f"  [SEARCH] Error: {e}")
        return "Search failed."

# ── Deepgram STT ──────────────────────────
def transcribe_ex(audio):
    """-> (transcript, detected_language_or_None). With ENABLE_MULTILINGUAL off the
    request is exactly the old en-US one and detected_language is None."""
    try:
        wav_bytes = numpy_to_wav_bytes(audio)
        options   = PrerecordedOptions(**language_support.stt_options())
        response   = dg_client.listen.prerecorded.v("1").transcribe_file(
            {"buffer": wav_bytes, "mimetype": "audio/wav"},
            options
        )
        channel = response.results.channels[0]
        text = channel.alternatives[0].transcript.strip()
        return text, getattr(channel, "detected_language", None)
    except Exception as e:
        print(f"  [STT]  Error: {e}")
        return "", None

def transcribe(audio):
    return transcribe_ex(audio)[0]

# ── Noise / echo-residue filter (LLM gate) ─
def is_real_speech(transcript, my_token):
    """Layer 2+3 of the echo/noise filter. Long transcripts are trusted
    outright (layer 2). Short/ambiguous ones go through a cheap, fast
    DeepSeek classification call (layer 3) to tell a genuine short
    utterance ("stop", "wait", "no") apart from noise/echo residue
    ("the", "uh", half a syllable of the agent's own voice)."""
    word_count = len(transcript.split())
    if word_count >= MIN_WORDS_FOR_TRUST:
        return True
    try:
        resp = deepseek_client.chat.completions.create(
            model    = current_llm_model(),
            messages = [
                {"role": "system", "content": (
                    "You filter short speech-to-text transcripts for a "
                    "voice assistant. Reply with exactly one word.\n"
                    "REAL — the transcript is a genuine, intentional "
                    "human utterance (a command, question, or word like "
                    "'stop', 'wait', 'no', 'hello').\n"
                    "NOISE — the transcript looks like a meaningless "
                    "fragment, mistranscribed background noise, or an "
                    "echo of the assistant's own voice."
                )},
                {"role": "user", "content": transcript}
            ],
            max_tokens  = 3,
            temperature = 0
        )
        if generation_token != my_token:
            return True  # stale check — don't block a newer segment on it
        verdict = (resp.choices[0].message.content or "").strip().upper()
        print(f"  [FILTER] \"{transcript}\" → {verdict}")
        return verdict.startswith("REAL")
    except Exception as e:
        print(f"  [FILTER] Classifier error: {e} — defaulting to REAL")
        return True  # fail open: never silently swallow real speech

# ── DeepSeek LLM ──────────────────────────
def _sync_verified_patient(patient_id, verified):
    """If the graph verified/registered a patient this turn, adopt it as the
    call's verified patient (updates verify_module + call_context + call_logs)."""
    if not verified or not patient_id:
        return
    current = verify_module.verified_patient
    if current and current.get("patient_id") == patient_id:
        return
    row = db.get_patient_summary(int(patient_id))
    p = row.get("patient") if row.get("ok") and row.get("found") else None
    if not p:
        return
    verify_module.verified_patient = {
        "patient_id": p["patient_id"],
        "name": p["full_name"],
        "dob": p["date_of_birth"],
        "mrn": p.get("mrn") or "",
        "language": p.get("preferred_language") or "English",
    }
    if call_id:
        db.set_call_patient(call_id, p["patient_id"], verified=True)
    refresh_call_context()
    print(f"  [VERIFY] Patient attached via graph tool: {p['full_name']} ({p['patient_id']})")


def _history_window(msgs, max_messages):
    """Return a suffix of `msgs`, <= max_messages long, that STARTS at a
    HumanMessage — so we never hand the LLM an orphan ToolMessage or a
    tool-call AIMessage whose ToolMessages got sliced off (DeepSeek 400:
    "Messages with role 'tool' must be a response to a preceding message
    with 'tool_calls'")."""
    if not msgs:
        return []
    human_ix = [i for i, m in enumerate(msgs) if isinstance(m, HumanMessage)]
    if not human_ix:
        return []                       # nothing safe to send
    start = human_ix[-1]                 # at least the latest exchange
    for i in human_ix:
        if len(msgs) - i <= max_messages:
            start = i
            break
    return list(msgs[start:])


def get_llm_response(transcript, my_token):
    """Run the LangGraph agent and stream its answer, with per-token fencing."""
    global conversation_history
    try:
        # Feature 2/9: a clear "no" discards an unconfirmed proposal before the graph runs
        pending_actions.note_caller_utterance(call_id, transcript)
        pid = (verify_module.verified_patient.get("patient_id")
               if verify_module.verified_patient else None)
        keep = MAX_HISTORY_MESSAGES if MAX_HISTORY_MESSAGES > 0 else 0
        with history_lock:
            full = list(conversation_history)
        recent = _history_window(full, keep) if keep else []
        older = full[:len(full) - len(recent)]   # not sent to the graph this turn
        state = {
            "messages": list(recent) + [HumanMessage(content=transcript)],
            "call_id": call_id,
            "patient_id": pid,
            "verified": bool(pid),
            "active_intent": "general",
            "context_block": (call_context_text
                              + (("\n\n" + language_support.language_note(language_support.STATE.code))
                                 if language_support.language_note(language_support.STATE.code) else "")),
            "language": language_support.STATE.code,
        }
        result = graph.run_agent(state, my_token, lambda: generation_token)
        if result.get("interrupted"):
            print("  [FENCE] Graph cancelled — interrupted")
            return None
        if result.get("failed"):
            print("  [GRAPH] Unrecoverable failure this turn — no answer produced")
            _handle_llm_failure()
            return None
        # A tool (verify_identity / register_patient) may have attached a
        # patient this turn — mirror that into the agent's own session state.
        _sync_verified_patient(result.get("patient_id"), result.get("verified"))
        text = (result.get("text") or "").strip()
        if not text:
            return None
        new_thread = list(result.get("messages", [])) or state["messages"]
        with history_lock:
            # older (un-sent) + the graph's returned thread, capped and snapped
            # to a HumanMessage boundary so the next turn stays valid.
            conversation_history[:] = _history_window(
                older + new_thread, CONVERSATION_HARD_CAP)
        print(f"  [LLM]  Full: \"{text}\"")
        return text
    except Exception as exc:
        print(f"  [GRAPH] Error: {exc}")
        _handle_llm_failure()
        return None


def _carry_verify_subflow_to_history(outcome="failed"):
    """ISSUE 4: push the name/DOB the caller already gave in the verify
    sub-flow into conversation_history (as a HumanMessage) so the LLM/
    registration path confirms them instead of re-asking from scratch. A
    HumanMessage is always a safe _history_window boundary, so this can't
    orphan a tool message."""
    msgs = subflow_context.carryover_messages(
        name=verify_state.get("name"), dob=verify_state.get("dob"), outcome=outcome)
    if not msgs:
        return
    with history_lock:
        conversation_history.extend(msgs)
    print(f"  [VERIFY] Carried sub-flow details into LLM context "
          f"(name={verify_state.get('name')!r}, dob={verify_state.get('dob')!r})")

# ── Turn logging helpers ──────────────────
def _detect_intent(transcript):
    """Best-effort intent label for a caller turn (pure, side-effect free)."""
    t = transcript.lower()
    for level in (1, 2):
        if any(k in t for k in EMERGENCY_KEYWORDS[level]):
            return f"emergency_l{level}"
    if needs_scheduling(transcript):
        return "schedule"
    if needs_search(transcript):
        return "search"
    if needs_verification(transcript):
        return "verification"
    if needs_intake(transcript):
        return "intake"
    if is_closing(transcript):
        return "farewell"
    return "general"


def _log_caller_turn(transcript):
    """Persist a caller turn (fire-and-forget). Called after both echo checks pass."""
    global pending_interrupt_flag
    if not call_id:
        return
    interrupted = pending_interrupt_flag
    pending_interrupt_flag = False
    # Prefer the active flow over keyword detection for the intent label.
    if intake_state["active"]:
        intent = "intake"
    elif verify_state["active"]:
        intent = "verification"
    else:
        intent = _detect_intent(transcript)
    db.log_turn(call_id, "caller", transcript, intent=intent,
                was_interrupted=interrupted)


def _log_agent_turn(text, intent="", was_interrupted=False):
    """Persist an agent turn with the measured TTFB latency (fire-and-forget)."""
    if not call_id:
        return
    db.log_turn(call_id, "agent", text, intent=intent,
                was_interrupted=was_interrupted, latency_ms=(last_latency_ms or 0))


def _start_followup(end_reason):
    """Feature 9: email a verified caller if the call ended abnormally or with an
    unconfirmed booking/cancel. Non-blocking; once per call; never raises."""
    try:
        pid = (verify_module.verified_patient.get("patient_id")
               if verify_module.verified_patient else None)
        return call_followup.start(call_id, pid, end_reason)
    except Exception as exc:
        print(f"  [FOLLOWUP] skipped: {exc}")
        return None


def _end_the_call(end_reason="caller_ended", line=None,
                  log_note="Caller signed off", intent="farewell"):
    """Speak one closing line, close the call, and signal the process to shut
    down (the main-thread `finally` does end_call + memory finalisation).
    Reused by the caller-farewell path, the max-call-duration wrap-up, and
    (via _handle_llm_failure) the graph-failure path — each just supplies its
    own end_reason/line."""
    print(f"  [CALL] {log_note} — ending the call")
    # abandon any half-finished sub-flow so it doesn't fire on the way out
    try:
        intake_state["active"] = False
        verify_state["active"] = False
    except Exception:
        pass
    line = line or "Thanks for calling City Hospital. Take care — goodbye."
    completed = rime_speak_raw(line, generation_token)
    _log_agent_turn(line, intent=intent, was_interrupted=not completed)
    if call_id:
        db.end_call(call_id, end_reason)
        _start_followup(end_reason)
    shutdown_event.set()


# ── Call-end memory finalisation ──────────
def _llm_summary(transcript):
    """Ask DeepSeek for a 2-3 sentence call summary."""
    resp = deepseek_client.chat.completions.create(
        model=current_llm_model(),
        messages=[
            {"role": "system", "content": "Summarize this hospital voice call in 2-3 plain sentences."},
            {"role": "user", "content": transcript},
        ],
        max_tokens=150, temperature=0.3,
    )
    return (resp.choices[0].message.content or "").strip()


def _llm_profile(transcript, summary, current_profile):
    """Ask DeepSeek for a rewritten <=150-word rolling profile (overwrite, not append)."""
    resp = deepseek_client.chat.completions.create(
        model=current_llm_model(),
        messages=[
            {"role": "system", "content": (
                "Write a <=150-word rolling profile of this patient, overwriting the "
                "previous one. Plain prose, no bullets. Include stable preferences and "
                "the context a future call would need.")},
            {"role": "user", "content": (
                f"Previous profile: {current_profile or '(none)'}\n\n"
                f"Call summary: {summary}\n\nCall transcript:\n{transcript}")},
        ],
        max_tokens=250, temperature=0.3,
    )
    return (resp.choices[0].message.content or "").strip()


def _message_line(m):
    """Render one LangChain message as 'role: text' for the summary prompt."""
    role = getattr(m, "type", "?") or "?"
    if role == "tool":
        return None  # skip raw tool JSON in the summary
    content = getattr(m, "content", "") or ""
    if isinstance(content, list):
        content = " ".join(
            (b.get("text", "") if isinstance(b, dict) else str(b)) for b in content)
    return f"{role}: {content}"


def _save_incomplete_call_summary():
    """Best-effort record of what was happening when the call had to end early
    due to an error, so a same-day callback can pick up from here (surfaced by
    db.get_call_context once the caller re-verifies — see graph_note there).
    Tries an LLM summary first, but falls back to a raw transcript excerpt if
    the LLM itself is what's degraded — this must not depend on the thing
    that just failed."""
    if not call_id:
        return
    pid = (verify_module.verified_patient.get("patient_id")
           if verify_module.verified_patient else None)
    try:
        with history_lock:
            turns = list(conversation_history)
        lines = [ln for ln in (_message_line(m) for m in turns) if ln]
        transcript = "\n".join(lines)[-4000:]
        summary = None
        if transcript:
            try:
                summary = _llm_summary(transcript)
            except Exception as exc:
                print(f"  [CALL] Could not summarise via LLM (also degraded): {exc}")
        if not summary:
            tail = " / ".join(lines[-4:]) if lines else "no conversation was captured"
            summary = f"Call ended early due to a technical error. Last exchange: {tail}"
        db.save_call_summary(call_id, pid, summary[:1000], outcome="incomplete_error")
        print("  [CALL] Saved incomplete-call summary for a same-day callback"
              + (f" (patient {pid})" if pid else " (caller not verified)"))
    except Exception as exc:
        print(f"  [CALL] Could not save incomplete-call summary: {exc}")


def _handle_llm_failure():
    """The graph/LLM broke outright this turn with nothing usable to say.
    Silence is the worst failure mode on a phone line, so: apologise, save
    what we have so a same-day callback can continue (db.get_call_context
    surfaces this once the caller re-verifies), and end the call cleanly."""
    line = ("I'm really sorry, I'm having some technical trouble right now and "
            "can't continue this call. I've saved what we discussed, so if you "
            "call back later today I can pick up right where we left off. "
            "Thank you for your patience.")
    _save_incomplete_call_summary()
    _end_the_call(end_reason="error_incomplete", line=line,
                 log_note="LLM/graph failure", intent="error_fallback")


_GENERIC_WRAPUP_WARNING = (
    "Just a heads up, we'll need to wrap up in a couple of minutes, "
    "so please go ahead with your question."
)


def _generate_wrapup_warning(seconds_left):
    """Ask the LLM, given the actual conversation so far, for a short
    context-aware 'we're almost out of time' line — e.g. nudging the caller
    to finish a booking they're mid-way through, rather than a generic
    warning. Returns None (never raises) if the LLM is unavailable; the
    caller falls back to _GENERIC_WRAPUP_WARNING in that case."""
    try:
        with history_lock:
            turns = list(conversation_history)
        lines = [ln for ln in (_message_line(m) for m in turns) if ln]
        if not lines:
            return None
        transcript = "\n".join(lines[-10:])
        resp = deepseek_client.chat.completions.create(
            model=current_llm_model(),
            messages=[
                {"role": "system", "content": (
                    "You are a hospital phone agent about to run out of call "
                    "time. In ONE short spoken sentence, tell the caller you're "
                    "almost out of time. If the conversation shows they're in "
                    "the middle of something specific (booking, giving details, "
                    "etc.), gently prompt them to finish that quickly. If they "
                    "already seem done, just say you'll need to wrap up soon. "
                    "No markdown, no lists, no more than two sentences.")},
                {"role": "user", "content": (
                    f"About {int(seconds_left)} seconds of call time left. "
                    f"Recent conversation:\n{transcript}")},
            ],
            max_tokens=60, temperature=0.4,
        )
        return (resp.choices[0].message.content or "").strip() or None
    except Exception as exc:
        print(f"  [WATCHDOG] Could not generate a context-aware wrap-up line: {exc}")
        return None


def _speak_wrapup_warning(seconds_left):
    """Background-thread worker: generate (or fall back to) the warning line
    and speak it. Kept off the watchdog loop's own thread so a slow LLM call
    never delays its other checks (silence watchdog, duration cap, etc.)."""
    line = _generate_wrapup_warning(seconds_left) or _GENERIC_WRAPUP_WARNING
    _speak_logged_line(line, generation_token, "wrapup_warning")


def _finalize_memory():
    """Generate a call summary and rewrite the rolling profile at call end. Runs in a
    background thread and is non-fatal: any failure just logs and skips."""
    global call_id
    if not call_id:
        return
    pid = (verify_module.verified_patient.get("patient_id")
           if verify_module.verified_patient else None)
    if not pid:
        return   # no identity -> no person to attach a summary/profile to
    try:
        with history_lock:
            turns = list(conversation_history)
        if not turns:
            return
        lines = [ln for ln in (_message_line(m) for m in turns) if ln]
        transcript = "\n".join(lines)[-4000:]

        current = db.get_call_context(patient_id=pid)
        current_profile = (current.get("rolling_profile", "") if current.get("ok") else "")

        summary = _llm_summary(transcript)
        profile = _llm_profile(transcript, summary, current_profile)

        if summary:
            db.save_call_summary(call_id, pid, summary)
        if profile:
            db.update_patient_profile(profile, patient_id=pid, call_id=call_id)
    except Exception as exc:
        print(f"  [MEMORY] Finalisation error (non-fatal): {exc}")

# ── Full pipeline ─────────────────────────
def on_segment(audio):
    """Thin wrapper: tracks that a turn is being processed (so the
    silence watchdog doesn't fire mid-turn) and always clears that flag,
    even on an early return or an error."""
    global active_processing
    with processing_lock:
        active_processing += 1
    try:
        _on_segment_impl(audio)
    finally:
        with processing_lock:
            active_processing -= 1

def _on_segment_impl(audio):
    global generation_token, emergency_active, is_speaking
    global last_latency_ms
    last_latency_ms = None   # reset per caller turn; set on first audio out
    my_token    = generation_token
    duration_ms = len(audio) / SAMPLE_RATE * 1000
    print(f"\n  [STT]  Sending {duration_ms:.0f}ms to Deepgram...")

    # ── Voice-print echo check — runs BEFORE STT ──
    # Content-independent: compares this clip's actual voice against
    # the agent's own recent TTS voice profile. Catches self-echo even
    # when STT would have transcribed it as something that doesn't
    # obviously match (garbled words, mid-sentence fragment, etc.), and
    # saves a wasted Deepgram call on audio we're about to discard.
    if is_echo_by_voice(audio):
        print(f"  [VOICE] Segment matches agent's own voice — skipping STT, ignored\n")
        return

    transcript, detected_lang = transcribe_ex(audio)
    if not transcript:
        print("  [STT]  Empty — ignored\n")
        return

    if generation_token != my_token:
        print("  [FENCE] STT stale — discarded\n")
        return

    print(f"  [STT]  \"{transcript}\"")

    # ── Text-level echo check — runs before ANY routing ──
    # If this transcript is substantially the agent's own recent
    # speech played back through the mic, it's acoustic echo, not a
    # real turn from the user. Checked first so it can't corrupt
    # intake/verify answers, get treated as an emergency, or spawn a
    # confused reply in the general Q&A flow.
    if is_echo_of_agent(transcript):
        print(f"  [ECHO]   Matches recent agent speech — ignored: \"{transcript}\"")
        # Text match confirmed this mic audio is our own echo. Feed it
        # back as a same-domain reference so the voice check (which
        # runs BEFORE STT, and can actually prevent the interrupt) gets
        # progressively better at catching echo in this room/setup.
        learn_echo_sample(audio)
        print()
        return

    # This segment passed BOTH echo checks (voice + text) — it's
    # genuine user speech. Feed it into the user-voice profile so
    # is_echo_by_voice() can start making the more reliable relative
    # (agent-cluster vs. user-cluster) comparison instead of leaning on
    # the absolute thresholds alone.
    learn_user_sample(audio)

    # Confirmed genuine caller speech — reset the silence watchdog's
    # clock and restore the noise gate if it was loosened while waiting.
    note_user_activity()
    language_support.STATE.observe(transcript, detected_lang)   # no-op unless ENABLE_MULTILINGUAL

    # Log the caller's turn now that it has passed both echo checks.
    _log_caller_turn(transcript)

    # ── Caller wants to end the call — say goodbye and shut down ──
    # Checked before intake/verify/general routing so "bye" always works,
    # but NOT over an emergency phrase in the same breath.
    if wants_to_end_call(transcript) and not _looks_emergency(transcript):
        _end_the_call()
        return

    # ── Repeat / slower / louder (Features 3 & 4) ──
    # Deterministic: never reaches the filler or the LLM, replays the last
    # substantive line VERBATIM through rime_speak_raw (same token fencing), and sits
    # before the intake/verify branches so "pardon?" mid-intake replays the question
    # instead of being stored as the answer. Never over an emergency phrase.
    if not _looks_emergency(transcript):
        _ctl = voice_controls.handle_controls(
            transcript, voice_controls.STATE, _speak_for_controls, my_token)
        if _ctl is not None:
            _log_agent_turn(_ctl[0], intent=_ctl[1], was_interrupted=not _ctl[2])
            return

    # ── Emergency check — runs before EVERYTHING ──
    # This is the first routing decision after the caller turn is logged
    # (and after the already-emergency-guarded end-call / voice-controls
    # checks above), so a life-threatening phrase said mid-intake or
    # mid-verification is never consumed as an answer — it always triggers
    # the emergency path.
    level, emergency_response = check_emergency(transcript)
    if level > 0:
        print(f"  [EMERGENCY] Bypassing normal routing")
        trigger_kw = next(
            (k for k in EMERGENCY_KEYWORDS[level] if k in transcript.lower()),
            "",
        )
        # Record the emergency against this call (patient_id only if verified).
        db.log_emergency_case(
            call_id, level,
            trigger_keyword=trigger_kw,
            transcript_excerpt=transcript,
            patient_id=(verify_module.verified_patient["patient_id"]
                        if verify_module.verified_patient else 0),
            action_advised=(emergency_response or ""),
        )
        # generation_token was already bumped by interrupt_rime() when
        # VAD detected this speech, so any prior play_interruptible()
        # loop already noticed and exited on its own (same thread it
        # started on) — no need to call sd.stop() here.
        is_speaking = False
        # Small pause so audio hardware resets
        time.sleep(0.3)
        emergency_active = True
        # Speak directly — no queue, no token check
        print(f"  [EMERGENCY] Speaking response...")
        record_agent_speech(emergency_response)
        voice_controls.STATE.remember_reply(emergency_response)
        try:
            resp = requests.post(
                RIME_URL,
                headers={
                    "Authorization": f"Bearer {RIME_API_KEY}",
                    "Content-Type": "application/json",
                    "Accept": "audio/pcm"
                },
                json={
                    "text": emergency_response,
                    "speaker": "astra",
                    "modelId": "coda",
                    "audioFormat": "pcm",
                    "samplingRate": RIME_SAMPLE_RATE
                }
            )
            if resp.status_code == 200:
                audio_np = (
                        np.frombuffer(resp.content, dtype=np.int16)
                        .astype(np.float32) / 32768.0
                )
                is_speaking = True
                # Emergency speech is never meant to be interrupted, so
                # pass the CURRENT generation_token as its own token —
                # play_interruptible will play it straight through.
                # Held under speak_lock so it can never overlap any other
                # audio piece (greeting / filler / a normal answer).
                with speak_lock:
                    play_interruptible(audio_np, RIME_SAMPLE_RATE, generation_token)
                is_speaking = False
                note_agent_activity()
                print(f"  [EMERGENCY] Done speaking.")
            else:
                print(f"  [EMERGENCY] Rime error: {resp.status_code}")
        except Exception as e:
            print(f"  [EMERGENCY] Speak error: {e}")
        finally:
            emergency_active = False
        generation_token +=1
        _log_agent_turn(emergency_response, intent=f"emergency_l{level}")
        return

    # filler + LLM run in parallel via get_llm_response
    # ── Intake flow — if active handle next question ──
    # Guarded with `not _looks_emergency(...)` as defense-in-depth: the
    # emergency block above already returns first, but this ensures an
    # emergency phrase can never be stored as an intake answer.
    if intake_state["active"] and not _looks_emergency(transcript):
        done, summary, next_question = handle_intake_step(transcript)
        if done:
            # Save intake if patient is verified (patient_id came from verification).
            if verify_module.verified_patient:
                from mock_db import save_intake
                save_intake(
                    verify_module.verified_patient["patient_id"],
                    get_intake_data(),
                )
            voice_controls.STATE.remember_reply(summary)
            completed = rime_speak_raw(summary, generation_token)
            _log_agent_turn(summary, intent="intake", was_interrupted=not completed)
        else:
            voice_controls.STATE.remember_reply(next_question)
            completed = rime_speak_raw(next_question, generation_token)
            _log_agent_turn(next_question, intent="intake", was_interrupted=not completed)
        return
    # ── Verification flow — if active handle next step ──
    # Guarded with `not _looks_emergency(...)` as defense-in-depth (see
    # the intake branch note above).
    if verify_state["active"] and not _looks_emergency(transcript):
        done, patient_data, next_prompt = handle_verify_step(transcript)
        if done:
            if patient_data:
                verify_module.verified_patient = patient_data
                db.set_call_patient(call_id, patient_data["patient_id"])
                refresh_call_context()
                print(f"  [VERIFY] Verified: {patient_data['name']}")
                line = (f"Thank you {patient_data['name'].split()[0]}. "
                        f"Identity confirmed. How can I help you?")
                voice_controls.STATE.remember_reply(line)
                completed = rime_speak_raw(line, generation_token)
                _log_agent_turn(line, intent="verification", was_interrupted=not completed)
            else:
                # Automated verification failed — carry the name/DOB the caller
                # already gave into the LLM's context so a follow-up turn
                # (registration) confirms them instead of re-asking (ISSUE 4).
                _carry_verify_subflow_to_history(outcome="failed")
                voice_controls.STATE.remember_reply(next_prompt)
                completed = rime_speak_raw(next_prompt, generation_token)
                _log_agent_turn(next_prompt, intent="verification", was_interrupted=not completed)
        else:
            voice_controls.STATE.remember_reply(next_prompt)
            completed = rime_speak_raw(next_prompt, generation_token)
            _log_agent_turn(next_prompt, intent="verification", was_interrupted=not completed)
        return
    # ── Echo / ambient-noise filter ──
    # Only gates the general free-form flow — never intake/verify
    # continuations (short answers like "yes" or a name are expected
    # there) and never emergencies (already handled above, unfiltered).
    if not is_real_speech(transcript, my_token):
        print(f"  [FILTER] Treated as noise/echo — ignored: \"{transcript}\"\n")
        return
    # ── Trigger intake after booking confirmed ──
    if needs_intake(transcript) and verify_module.verified_patient:
        patient_name = verify_module.verified_patient["name"]
        print(f"  [INTAKE] Triggered for {patient_name}")
        prompt = start_intake(patient_name)
        voice_controls.STATE.remember_reply(prompt)
        _done = rime_speak_raw(prompt, generation_token)
        _log_agent_turn(prompt, intent="intake", was_interrupted=not _done)
        return
    # ── Trigger verification if needed ──
    if needs_verification(transcript) and not verify_module.verified_patient:
        print(f"  [VERIFY] Identity required — starting verification")
        prompt = start_verification()
        voice_controls.STATE.remember_reply(prompt)
        _done = rime_speak_raw(prompt, generation_token)
        _log_agent_turn(prompt, intent="verification", was_interrupted=not _done)
        return
    # ── Filler + answer — filler COVERS the LLM latency (ISSUE 3) ──
    # The filler plays on its own thread WHILE the LLM graph runs here
    # concurrently, so the caller hears the filler during the wait instead of
    # the filler playing and then dead air (the code used to run them
    # sequentially despite the comment claiming parallel). The filler holds
    # speak_lock while it plays and we JOIN it before speaking the answer, so
    # the answer can never overlap or cut off the filler, and filler-before-
    # answer order is preserved. Same my_token throughout: a real barge-in
    # cancels both via the EXISTING fence (no change to the fencing contract,
    # speak_lock, or playback threading). No per-sentence streaming.
    # On a clear sign-off turn a filler before the one-line goodbye just sounds
    # like stalling, so skip it.
    filler_thread = None
    if is_closing(transcript):
        print("  [FILLER] Skipped — caller is signing off")
    else:
        filler = choose_filler(transcript)
        print(f"  [FILLER] \"{filler}\"")

        def _play_filler(_text=filler, _tok=my_token):
            fdone = rime_speak_raw(_text, _tok)
            _log_agent_turn(_text, intent="filler", was_interrupted=not fdone)

        filler_thread = threading.Thread(target=_play_filler, daemon=True)
        filler_thread.start()

    # LLM graph runs concurrently with the filler playback above.
    reply = get_llm_response(transcript, my_token)

    # Let the filler finish before the answer so it is heard to completion and
    # never overlaps/clips the answer (speak_lock also guarantees no overlap).
    if filler_thread is not None:
        filler_thread.join()

    if reply is None:
        # A genuine graph failure already spoke its own apology and set
        # shutdown_event (see _handle_llm_failure) — don't print a
        # contradictory "discarded" line on top of that.
        if not shutdown_event.is_set():
            print("  [FENCE] LLM stale — discarded\n")
        return

    if generation_token != my_token:
        print("  [FENCE] LLM result stale — discarded\n")
        return

    # Short natural beat between the filler and the answer.
    time.sleep(0.3)

    if generation_token != my_token:
        print("  [FENCE] Answer discarded — interrupted during filler\n")
        return

    # Speak the full reply as ONE Rime call. Sentence-by-sentence
    # streaming was tried for lower time-to-first-audio, but each
    # sentence got its own separate TTS call — its own prosody and
    # intonation reset — which is what made the voice sound
    # stitched-together instead of one continuous utterance. One call
    # over the whole reply costs a bit more latency before speech
    # starts, but sounds natural start to finish.
    print(f"  [RIME] Speaking answer...")
    reply_lang = language_support.STATE.tts_lang()   # None == English (unchanged)
    voice_controls.STATE.remember_reply(reply, reply_lang)   # remembered BEFORE speaking, so a barge-in can still replay it
    completed = rime_speak_raw(reply, my_token, lang=reply_lang)
    _log_agent_turn(reply, intent=_detect_intent(transcript), was_interrupted=not completed)
    if completed:
        print(f"  [RIME] Done.")
    else:
        print(f"  [RIME] Interrupted.")
    print()

# ── VAD ───────────────────────────────────
speaking         = False
speech_buffer    = []
silence_start    = None
candidate_buffer = []   # frames accumulated while probing a possible
candidate_frames = 0    # speech onset, before it's confirmed sustained

def score_frame(frame):
    if len(frame) != 512:
        frame = np.resize(frame, 512)
    tensor = torch.FloatTensor(frame).unsqueeze(0)
    with torch.no_grad():
        return vad_model(tensor, SAMPLE_RATE).item()

def frame_rms(frame):
    return float(np.sqrt(np.mean(np.square(frame)) + 1e-12))

def db_above_floor(rms, floor):
    return 20.0 * np.log10((rms + 1e-12) / (floor + 1e-12))

noise_floor       = 1e-3     # adaptive ambient-noise estimate, owned solely by vad_reader
gate_rejecting    = False    # true while mid-way through a run of gate-rejected frames

# Live copy of the noise-gate margin. Normally == NOISE_GATE_MARGIN_DB,
# but the silence watchdog temporarily lowers it (making the gate more
# sensitive) when the caller has gone quiet and might just be too soft
# to register. Restored to NOISE_GATE_MARGIN_DB as soon as real caller
# speech is heard again.
gate_margin_db    = NOISE_GATE_MARGIN_DB

# While the agent is talking, its own voice leaking into the mic (open-speaker
# echo) sits well above true silence but is NOT the caller — telling the two
# apart is exactly what is_echo_by_voice()/BARGE_IN below already do, reliably,
# right after this gate. So the coarse RMS gate can afford to be more lenient
# specifically during agent speech: it just has to let a real interruption
# through to that accurate check, not reject it on volume alone first.
# Independent of the silence-watchdog relaxation above (that only fires on the
# caller's turn, this only fires on the agent's).
#
# ISSUE 1 — a QUIET real barge-in was being eaten here ("need 2.0dB — agent
# speaking") before the voice-print check ever ran. Default RELAX is now large
# enough to drop the required margin to the FLOOR (~0dB) during agent speech,
# so even a soft interruption starts a candidate run and reaches the accurate
# voice/echo decider. FLOOR is a hard minimum so the bar can't go negative.
BARGE_IN_GATE_RELAX_DB = float(os.environ.get("BARGE_IN_GATE_RELAX_DB", "6"))
BARGE_IN_GATE_FLOOR_DB = float(os.environ.get("BARGE_IN_GATE_FLOOR_DB", "0"))

def calibrate_noise_floor(duration_s=CALIBRATION_SECONDS):
    """Startup step: measure the room's actual ambient noise level for a
    few seconds BEFORE the agent starts listening for real, instead of
    guessing a constant and slowly learning it live while sessions are
    already underway. Must be called after the mic InputStream is
    running (so the ring buffer is actually filling) and before
    vad_reader's thread starts (both read from the same ring buffer —
    running them concurrently would race over the same frames)."""
    global noise_floor
    print(f"Calibrating ambient noise level ({duration_s:.1f}s — stay quiet)...")
    samples  = []
    deadline = time.time() + duration_s
    while time.time() < deadline:
        frame = ring.read(512)
        if frame is None:
            time.sleep(0.01)
            continue
        samples.append(frame_rms(frame))
    if samples:
        measured    = float(np.median(samples))
        noise_floor = min(NOISE_FLOOR_MAX, max(measured * CALIBRATION_MARGIN, 1e-4))
        print(f"Calibration done — ambient level {measured:.4f}, "
              f"noise floor set to {noise_floor:.4f} "
              f"({len(samples)} frames sampled)")
    else:
        print("Calibration captured no audio — keeping default noise floor "
              "(check the mic device).")

def vad_reader():
    global speaking, speech_buffer, silence_start
    global candidate_buffer, candidate_frames
    global noise_floor, gate_rejecting
    global segment_end_time, pending_interrupt_flag
    print("Listening — speak now.\n")
    while not shutdown_event.is_set():
        frame = ring.read(512)
        if frame is None:
            time.sleep(0.01)
            continue
        prob = score_frame(frame)
        rms  = frame_rms(frame)
        now  = time.time()
        bar  = "#" * int(prob * 20)
        print(f"  VAD [{bar:<20}] {prob:.2f}", end="\r")
        if prob >= SPEECH_THRESHOLD:
            if speaking:
                speech_buffer.append(frame.copy())
            else:
                # Not committed yet — this might be real speech onset,
                # or it might be a click/pop/echo blip. Buffer it and
                # only commit (interrupt + start segment) once we've
                # seen MIN_SPEECH_FRAMES of continuous high confidence.
                margin_db = db_above_floor(rms, noise_floor)
                # Barge-in attempts (agent currently talking) get a lower bar
                # here — the precise voice/echo check right below is what
                # actually protects against self-echo, so this coarse gate
                # only needs to avoid blocking a real interruption outright.
                # (ISSUE 1: during agent speech this is ~0dB by default so a
                # quiet real interruption is not eaten before the voice check.)
                required_db = required_gate_db(
                    gate_margin_db, is_speaking,
                    relax_db=BARGE_IN_GATE_RELAX_DB, floor_db=BARGE_IN_GATE_FLOOR_DB)
                if margin_db < required_db:
                    # Speech-shaped per Silero, but not clearly louder
                    # than ambient noise — likely a quiet hum/hiss the
                    # VAD misjudged. Don't let it start a candidate run.
                    # Print once per rejected run (not every 32ms frame)
                    # so it's actually possible to tell "the gate ate
                    # this" apart from "STT failed" or "didn't trigger
                    # VAD at all" — this was previously silent.
                    if not gate_rejecting:
                        print(f"\n  [GATE]   Too quiet to count as speech: "
                              f"{margin_db:.1f}dB above floor "
                              f"(need {required_db}dB{' — agent speaking' if is_speaking else ''}, "
                              f"floor={noise_floor:.4f})")
                        gate_rejecting = True
                    candidate_buffer = []
                    candidate_frames = 0
                    silence_start = None
                    continue
                gate_rejecting = False
                candidate_buffer.append(frame.copy())
                candidate_frames += 1
                if candidate_frames >= MIN_SPEECH_FRAMES:
                    # ── Echo gate — MUST run before interrupt_rime() ──
                    # This is the only place an interrupt can be
                    # prevented. Checking for echo later (in on_segment,
                    # after STT) is useless: by then the answer has
                    # already been killed. If the agent is currently
                    # speaking and this candidate audio is its own voice
                    # coming back through the mic, drop it and keep
                    # playing — do NOT interrupt.
                    if is_speaking:
                        if not BARGE_IN:
                            # Half-duplex mode: never interrupt.
                            candidate_buffer = []
                            candidate_frames = 0
                            continue
                        candidate_audio = np.concatenate(candidate_buffer)
                        if is_echo_by_voice(candidate_audio):
                            print(f"\n  [VOICE] Own voice via mic — not interrupting")
                            candidate_buffer = []
                            candidate_frames = 0
                            continue
                    pending_interrupt_flag = is_speaking  # barge-in over agent speech?
                    interrupt_rime()
                    note_user_activity()   # caller is talking — reset silence watchdog
                    print(f"\n  [VAD] Speech START")
                    speaking      = True
                    speech_buffer = candidate_buffer
                    candidate_buffer = []
                    candidate_frames  = 0
            silence_start = None
        else:
            # Dipped below threshold — if we hadn't committed yet, this
            # candidate run wasn't sustained speech; drop it (likely a
            # noise/echo blip, not a real interruption).
            candidate_buffer = []
            candidate_frames = 0
            # Silero confirms this frame is non-speech — safe to fold
            # into the ambient noise floor estimate. Only updated here,
            # never from speech-shaped frames, so real speech can't
            # drag the floor up and make the gate easier to beat.
            # Capped at NOISE_FLOOR_MAX so a one-off loud non-speech
            # sound (cough, mic bump, door slam) can't permanently push
            # the floor — and therefore the bar for "loud enough" —
            # up for the rest of the session.
            # Also frozen while the agent is talking: sub-threshold echo
            # bleed from its own voice is not ambient room noise, and
            # letting it train the floor upward was making the gate
            # progressively HARDER to beat for a real interruption the
            # longer the agent spoke — exactly backwards from what we want.
            if not speaking and not is_speaking:
                noise_floor = min(
                    NOISE_FLOOR_MAX,
                    (1 - NOISE_FLOOR_EMA_ALPHA) * noise_floor +
                    NOISE_FLOOR_EMA_ALPHA * rms
                )
            if speaking:
                if silence_start is None:
                    silence_start = now
                elif (now - silence_start) * 1000 > SILENCE_MS:
                    audio       = np.concatenate(speech_buffer)
                    duration_ms = len(audio) / SAMPLE_RATE * 1000
                    if duration_ms > SEGMENT_MIN_MS:
                        segment_end_time = time.time()   # TTFB start: caller finished
                        threading.Thread(
                            target = on_segment,
                            args   = (audio,),
                            daemon = True
                        ).start()
                    else:
                        print(f"  [VAD] Too short — ignored")
                    speech_buffer = []
                    speaking      = False
                    silence_start = None

# ── Mic Callback ──────────────────────────
def mic_callback(indata, frames, time_info, status):
    if status:
        print("Mic warning:", status)
    ring.push(indata[:, 0])

# ── Pluggable audio INPUT seam ────────────
# An external driver (the web server) pushes 16kHz mono float32 frames into the
# SAME ring buffer the local mic fills, so everything downstream (VAD, echo,
# routing) is identical regardless of where the audio came from.
def feed_audio(frame):
    """Push a 16kHz mono float32 frame into the ring (same shape as the mic
    callback's indata[:, 0]). No-op on an empty frame."""
    arr = np.asarray(frame, dtype=np.float32).reshape(-1)
    if arr.size:
        ring.push(arr)

def current_status():
    """Best-effort call state for the UI, derived from existing globals only
    (reads nothing it mutates, changes no routing). One of
    'speaking' | 'thinking' | 'listening'."""
    if is_speaking or emergency_active:
        return "speaking"
    if segment_end_time is not None:
        return "thinking"
    return "listening"

# ── Session runner ────────────────────────
# ONE implementation of the whole call lifecycle (VAD reader, calibration,
# greeting, watchdogs, per-call state reset, clean shutdown). Both front-ends
# share it so the turn-routing can never drift:
#   * Terminal  → run_session(use_local_audio=True)  — opens the local mic
#                 InputStream + plays on the local speaker (default, unchanged).
#   * Web server→ run_session(use_local_audio=False, on_agent_audio=hook)
#                 — no local streams; mic frames arrive via feed_audio() and
#                 agent audio leaves via the output hook.
# Only WHERE audio enters/leaves changes; everything downstream is identical.
def run_session(use_local_audio=True, on_agent_audio=None,
                 llm_provider=None, llm_api_key=None, llm_model=None):
    """llm_provider/llm_api_key/llm_model: a visitor-supplied LLM key for this
    call only (web mode, "bring your own API key"). Left as None (the
    terminal-mode default), the call keeps using the host's own
    DEEPSEEK_API_KEY from .env, exactly as before this feature existed."""
    global call_id, gate_margin_db, last_user_ts, last_agent_ts
    # Install (or clear) the audio-output sink for this session.
    set_output_hook(on_agent_audio)
    # Point this call's LLM traffic at the visitor's own key/provider, or
    # back at the host's DeepSeek key if none was supplied. An unknown
    # provider name (shouldn't happen — server.py validates it first) falls
    # back to the host's key rather than crashing the session thread.
    if llm_api_key:
        try:
            configure_llm(llm_provider, llm_api_key, llm_model)
            graph.configure_llm(llm_provider, llm_api_key, llm_model)
        except KeyError:
            print(f"  [LLM] unknown provider {llm_provider!r} — using host default")
            clear_llm()
            graph.clear_llm()
    else:
        clear_llm()
        graph.clear_llm()
    # Fresh session: make sure the shutdown flag from any prior run is cleared.
    shutdown_event.clear()
    # vad_reader isn't started yet — it and calibrate_noise_floor() both
    # read from `ring`, and running them at the same time would race over
    # the same frames. Calibration has to finish and hand off cleanly
    # before vad_reader's loop starts consuming the buffer.
    t = threading.Thread(target=vad_reader, daemon=True)
    # Local path owns a real mic InputStream; the server path drives the ring
    # via feed_audio() instead, so there is no local stream to open.
    stream_cm = nullcontext()
    if use_local_audio:
        stream_cm = sd.InputStream(
            samplerate = SAMPLE_RATE,
            channels   = CHANNELS,
            dtype      = "float32",
            blocksize  = FRAME_SIZE,
            callback   = mic_callback,
            device     = AUDIO_INPUT_DEVICE
        )
    try:
        with stream_cm:
            calibrate_noise_floor()
            t.start()
            # ── Start the call session (UUID call_id) + reset history ──
            _start_res = db.start_call()
            call_id = str(_start_res.get("call_id") or uuid.uuid4())
            call_start_ts = time.time()
            max_duration_warned = False
            with history_lock:
                conversation_history.clear()
            print(f"  [CALL] Started call {call_id}")
            mock_db_module.set_call_id(call_id)
            voice_controls.STATE.reset()
            language_support.STATE.reset()
            pending_actions.reset()
            call_followup.reset()
            refresh_call_context()
            # Wire the web-search tool into the graph and build it once.
            graph.set_web_search(web_search)
            # lets a tool notice a barge-in while it runs and refuse to commit a write
            graph.set_token_getter(lambda: generation_token)
            graph.compile()
            try:
                import mailer
                print(f"  [MAIL] {mailer.status()}")
            except Exception:
                pass
            # ── Opening greeting — plays once, before the idle loop ──
            # Runs in a daemon thread so the existing interrupt logic handles
            # it if the caller speaks mid-greeting (VAD bumps generation_token,
            # play_interruptible stops on its own).
            GREETING = ("Hi, thanks for calling City Hospital. "
                        "How can I help you today?")
            threading.Thread(
                target = _speak_logged_line,
                args   = (GREETING, generation_token, "greeting", True),
                daemon = True
            ).start()
            print("Agent started. Speak to begin. Ctrl+C to stop.\n")

            # ── Silence / re-engagement watchdog ──
            # If it's the caller's turn (agent spoke last) and we've heard
            # nothing for SILENCE_PROMPT_AFTER_S, the caller may just be
            # quiet — or too soft for the noise gate. Loosen the gate and
            # speak a short "are you there?" line, up to MAX_SILENCE_PROMPTS
            # times. Everything resets the moment real caller speech returns
            # (note_user_activity → last_user_ts changes).
            last_user_ts = last_agent_ts = time.time()
            prev_user_ts       = last_user_ts
            silence_prompts    = 0
            while not shutdown_event.is_set():
                time.sleep(0.2)

                # Caller spoke since last check → clear the alarm + restore gate.
                if last_user_ts != prev_user_ts:
                    prev_user_ts    = last_user_ts
                    silence_prompts = 0
                    if gate_margin_db != NOISE_GATE_MARGIN_DB:
                        gate_margin_db = NOISE_GATE_MARGIN_DB
                        print(f"  [WATCHDOG] Caller responded — noise gate back "
                              f"to {gate_margin_db:.1f}dB")

                # Don't nag — or wrap up — while the agent is talking, mid-turn,
                # in an emergency, or while the caller is actively being recorded.
                with processing_lock:
                    busy = active_processing > 0
                if is_speaking or emergency_active or speaking or busy:
                    continue

                # ── Max call duration safety cap ──
                # Checked only when the line is idle (never mid-turn/emergency),
                # same as the silence watchdog below.
                call_elapsed = time.time() - call_start_ts
                if call_elapsed >= MAX_CALL_DURATION_S:
                    _end_the_call(
                        end_reason="max_duration_reached",
                        line=("We've reached the time limit for this call, so I need "
                              "to wrap up here. Thanks for calling City Hospital — "
                              "goodbye."),
                        log_note=f"Max call duration ({MAX_CALL_DURATION_S:.0f}s) reached",
                    )
                    continue   # shutdown_event is now set; loop exits next check
                if (not max_duration_warned
                        and MAX_CALL_DURATION_S - call_elapsed <= MAX_CALL_WARNING_S):
                    max_duration_warned = True
                    seconds_left = MAX_CALL_DURATION_S - call_elapsed
                    print(f"  [WATCHDOG] Approaching max call duration "
                          f"({seconds_left:.0f}s left) — asking the LLM for a "
                          f"context-aware wrap-up line")
                    # LLM call (can take a moment) + speaking both run off this
                    # loop's own thread so neither delays the watchdog's cadence.
                    threading.Thread(
                        target = _speak_wrapup_warning,
                        args   = (seconds_left,),
                        daemon = True
                    ).start()

                waiting_since = max(last_user_ts, last_agent_ts)
                quiet_for     = time.time() - waiting_since
                if quiet_for < SILENCE_PROMPT_AFTER_S or silence_prompts >= MAX_SILENCE_PROMPTS:
                    continue

                # Loosen the gate once (first prompt) so a soft-spoken caller
                # is more likely to register on their next word.
                if gate_margin_db == NOISE_GATE_MARGIN_DB:
                    gate_margin_db = max(1.0, NOISE_GATE_MARGIN_DB - SILENCE_GATE_RELAX_DB)
                    print(f"\n  [WATCHDOG] {quiet_for:.0f}s of silence — loosening "
                          f"noise gate to {gate_margin_db:.1f}dB")

                line = SILENCE_PROMPTS[min(silence_prompts, len(SILENCE_PROMPTS) - 1)]
                print(f"  [WATCHDOG] Checking the line: \"{line}\"")
                threading.Thread(
                    target = _speak_logged_line,
                    args   = (line, generation_token, "silence_prompt"),
                    daemon = True
                ).start()
                silence_prompts += 1
    except KeyboardInterrupt:
        print("\nStopping — waiting for audio threads to finish...")
    finally:
        # Signal the daemon thread to exit its loop on its own next
        # iteration, then wait for it — instead of letting the process
        # tear down out from under it mid torch/PortAudio call, which is
        # what was causing the segfault on Ctrl+C.
        shutdown_event.set()
        if t.ident is not None:   # only join if it actually got started
            t.join(timeout=2)
        # Finalise the call session (records ended_at + end_reason + duration)
        # and flush the DB writer queue. Wrapped defensively so a DB error here
        # can never mask the clean shutdown or crash the process.
        try:
            if call_id:
                # Generate the call summary + rewrite the rolling profile in a
                # background thread, then wait a bounded time so it finishes before
                # we flush the DB writer and exit.
                mem_thread = threading.Thread(target=_finalize_memory, daemon=True)
                mem_thread.start()
                end_res = db.end_call(call_id, "agent_shutdown") or {}
                # the stored reason wins: a clean goodbye already recorded 'caller_ended'
                _fu = _start_followup(end_res.get("end_reason") or "agent_shutdown")
                if end_res.get("ok"):
                    print(f"  [CALL] Ended {call_id} — "
                          f"{end_res.get('duration_s', '?')}s, "
                          f"{end_res.get('turn_count', 0)} turns")
                mem_thread.join(timeout=8)
                if _fu is not None:
                    _fu.wait(3)      # bounded: a slow mail server can never hang shutdown
                db.shutdown()
        except Exception as exc:
            print(f"  [CALL] Finalisation error (non-fatal): {exc}")
        # Detach the output sink so a later session starts clean.
        set_output_hook(None)
        print("Agent stopped.")


# ── Entry point ───────────────────────────
# Terminal front-end: identical behaviour to before — local mic + speaker.
if __name__ == "__main__":
    run_session(use_local_audio=True)