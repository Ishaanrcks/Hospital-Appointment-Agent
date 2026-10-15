"""Per-call session store for *proposed-but-unconfirmed* appointment changes.

Why this exists (Feature 2)
---------------------------
book / cancel / reschedule used to hit the database the instant the LLM called
the tool. They are now two-step: the tool PROPOSES (records a pending action
here, writes nothing) and a separate `confirm_pending_action` tool executes it
-- but only if the code below agrees the caller really said "yes" in a LATER
turn. The check is deterministic and lives in code, not in the prompt, so a
model that calls "confirm" in the same turn (or on a noisy/ambiguous reply)
cannot write.

Why a module-level store, and not AgentState
--------------------------------------------
The graph is stateless between turns (agent.py owns the history). A pending
action must survive across turns AND remain readable at call end by Feature 9
(the dropped-call email) even if the graph itself failed. So it lives here,
keyed by call_id, exactly like mock_db keeps its session state.

This module is pure Python (no audio / network / LLM imports) so it can be unit
tested without a microphone.
"""
import re
import threading
import time
import os

PENDING_TTL_S = float(os.environ.get("PENDING_TTL_S", "600"))

_LOCK = threading.RLock()
_PENDING = {}          # call_key -> pending dict (status 'pending')
_RESOLVED = {}         # call_key -> list of resolved records (audit trail)
_CONFIRM_FAILURES = {}  # call_key -> list of {"appt":..., "reason":..., "error":...}


def _key(call_id):
    return (call_id or "").strip() or "__no_call__"


# ─────────────────────────────────────────────────────────────────────────────
#  Deterministic yes / no detection
# ─────────────────────────────────────────────────────────────────────────────
_TOKEN_RE = re.compile(r"[a-z0-9']+")

# single-word affirmations
_AFFIRM_WORDS = {
    "yes", "yeah", "yep", "yup", "yea", "ya", "sure", "ok", "okay", "k",
    "correct", "confirm", "confirmed", "absolutely", "definitely", "perfect",
    "fine", "alright", "affirmative", "mhm", "mmhmm", "uhhuh", "indeed",
    "great", "right",
}
# multi-word affirmations (matched on the normalised, space-joined text)
_AFFIRM_PHRASES = (
    "go ahead", "do it", "book it", "book that",
    "that's right", "thats right", "that is right", "that's correct",
    "thats correct", "that is correct", "that works", "sounds good",
    "sounds great", "please do", "yes please", "uh huh", "mm hmm", "mm-hmm",
    "that's fine", "thats fine", "that is fine",
)

# anything here means "this is NOT a clean yes" (a refusal, a hesitation, or a
# change to the proposal). Err on the side of NOT confirming: a wrongly
# withheld confirmation costs one extra question; a wrongly accepted one
# costs a real appointment.
_BLOCKERS = {
    "no", "nope", "nah", "not", "never", "don't", "dont", "doesn't", "doesnt",
    "didn't", "didnt", "isn't", "isnt", "wasn't", "wasnt", "won't", "wont",
    "can't", "cant", "cannot", "wrong", "incorrect", "mistake", "wait", "hold",
    "stop", "actually", "instead", "but", "however", "change", "different",
    "another", "rather", "maybe", "later", "nevermind", "forget", "leave",
    "hang", "sorry", "what", "which", "why", "how", "when", "whether",
    "unsure", "unsure", "hmm", "um", "uh",
}
# clear refusals only (used to DISCARD a pending action, never to accept one)
_DECLINE_WORDS = {
    "no", "nope", "nah", "never", "nevermind", "don't", "dont", "not", "stop",
    "forget", "leave", "wrong", "incorrect", "mistake", "wasn't", "wasnt",
    "isn't", "isnt", "won't", "wont",
}
_DECLINE_PHRASES = ("leave it", "forget it", "never mind", "don't do", "dont do",
                    "do not", "hold off", "not now", "no thanks", "no thank you")

_WEEKDAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
             "sunday", "mon", "tue", "tues", "wed", "thu", "thur", "thurs",
             "fri", "sat", "sun"}
_MONTHS = {"january", "february", "march", "april", "may", "june", "july",
           "august", "september", "october", "november", "december", "jan",
           "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct",
           "nov", "dec"}
_NUMBER_WORDS = {"one", "two", "three", "four", "five", "six", "seven", "eight",
                 "nine", "ten", "eleven", "twelve", "thirteen", "fourteen",
                 "fifteen", "twenty", "thirty", "forty", "fifty", "noon",
                 "midnight", "o'clock", "oclock", "am", "pm", "morning",
                 "afternoon", "evening", "tonight", "tomorrow", "today",
                 "next", "week", "weekend", "day"}
_RISKY = _WEEKDAYS | _MONTHS | _NUMBER_WORDS


_HOUR_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
               7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven",
               12: "twelve"}
_MIN_WORDS = {0: "o'clock", 5: "five", 10: "ten", 15: "fifteen quarter",
              20: "twenty", 25: "twenty five", 30: "thirty half",
              35: "thirty five", 40: "forty", 45: "forty five quarter",
              50: "fifty", 55: "fifty five"}


def time_words(hhmm):
    """'14:30' -> 'two thirty half 2 30 pm' : every way a caller might echo
    the time, so a faithful 'yes, two thirty works' is not rejected."""
    try:
        h, m = (int(x) for x in str(hhmm).split(":")[:2])
    except (ValueError, TypeError):
        return ""
    h12 = h % 12 or 12
    ap = "am" if h < 12 else "pm"
    return (f"{_HOUR_WORDS.get(h12, h12)} {_MIN_WORDS.get(m, m)} "
            f"{h12} {m:02d} {h} {m} {ap}")


def _norm(text):
    t = (text or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    return t


def _tokens(text):
    return _TOKEN_RE.findall(_norm(text))


def is_decline(text):
    """True when the caller clearly refuses / withdraws ("no", "leave it", ...).
    Deliberately broad: it is only used to DISCARD a pending proposal."""
    t = _norm(text)
    toks = set(_tokens(t))
    if toks & _DECLINE_WORDS:
        return True
    return any(p in t for p in _DECLINE_PHRASES)


def is_affirmative(text, proposal_summary=""):
    """True only for a CLEAN yes to the proposal just read back.

    Rules (all must hold):
      * 1..10 words, contains an affirmation word/phrase;
      * no refusal / hesitation / change word (see _BLOCKERS) and no '?';
      * no weekday / month / number / time word that is NOT already in the
        proposal summary (so "yes, at three" does not confirm a 2:30 booking).
    """
    raw = _norm(text)
    toks = _tokens(raw)
    if not toks or len(toks) > 10:
        return False
    if "?" in raw:
        return False
    joined = " ".join(toks)
    has_affirm = (any(t in _AFFIRM_WORDS for t in toks)
                  or any(p in joined or p in raw for p in _AFFIRM_PHRASES))
    if not has_affirm:
        return False
    if any(t in _BLOCKERS for t in toks):
        return False
    summary_toks = set(_tokens(proposal_summary))
    for t in toks:
        if t in summary_toks:
            continue
        if t in _RISKY or any(ch.isdigit() for ch in t):
            return False
    return True


# ─────────────────────────────────────────────────────────────────────────────
#  Pending-action lifecycle
# ─────────────────────────────────────────────────────────────────────────────
def propose(call_id, action, params, summary, patient_id,
            human_id=None, human_text="", match_text=None):
    """Record a proposal (replacing any earlier pending one for this call).
    Nothing is written to the database. Returns a copy of the record."""
    rec = {
        "call_id": (call_id or ""),
        "action": action,                 # 'book' | 'cancel' | 'reschedule'
        "params": dict(params or {}),
        "summary": summary,
        # words a faithful "yes" may echo back (spoken time forms etc.); used only
        # by the risky-token check in is_affirmative()
        "match_text": match_text or summary,
        "patient_id": patient_id,
        "human_id": human_id,             # id of the caller message that led to it
        "human_text": human_text or "",
        "created": time.time(),
        "status": "pending",
    }
    with _LOCK:
        old = _PENDING.get(_key(call_id))
        if old is not None:
            _RESOLVED.setdefault(_key(call_id), []).append(
                dict(old, status="superseded", resolved=time.time()))
        _PENDING[_key(call_id)] = rec
    return dict(rec)


def get(call_id):
    """The call's still-pending proposal (a copy), or None."""
    with _LOCK:
        rec = _PENDING.get(_key(call_id))
        return dict(rec) if rec else None


def resolve(call_id, outcome):
    """Mark the pending proposal finished (outcome: 'executed' | 'declined' |
    'failed' | 'expired'). Returns the resolved record or None."""
    with _LOCK:
        rec = _PENDING.pop(_key(call_id), None)
        if rec is None:
            return None
        rec = dict(rec, status=outcome, resolved=time.time())
        _RESOLVED.setdefault(_key(call_id), []).append(rec)
        return rec


def resolved(call_id):
    with _LOCK:
        return [dict(r) for r in _RESOLVED.get(_key(call_id), [])]


def reset(call_id=None):
    """Forget everything for one call (or all calls when call_id is None)."""
    with _LOCK:
        if call_id is None:
            _PENDING.clear()
            _RESOLVED.clear()
            _CONFIRM_FAILURES.clear()
        else:
            k = _key(call_id)
            _PENDING.pop(k, None)
            _RESOLVED.pop(k, None)
            _CONFIRM_FAILURES.pop(k, None)


def check_confirmable(pending, patient_id, human_id, human_text, now=None):
    """(ok, reason). `human_*` describe the caller's LATEST message.

    reasons: no_pending | expired | wrong_patient | same_turn | declined |
             not_affirmative | ok
    """
    if not pending:
        return False, "no_pending"
    now = time.time() if now is None else now
    if now - pending.get("created", now) > PENDING_TTL_S:
        return False, "expired"
    if pending.get("patient_id") != patient_id:
        return False, "wrong_patient"
    # The caller must have spoken AGAIN since the proposal. Compare by message
    # id when both exist, else by text (a bare "yes" never equals the original
    # request, so the text fallback can only err toward refusing).
    p_id, h_id = pending.get("human_id"), human_id
    if p_id is not None and h_id is not None:
        if p_id == h_id:
            return False, "same_turn"
    elif (pending.get("human_text") or "").strip() == (human_text or "").strip():
        return False, "same_turn"
    if is_decline(human_text):
        return False, "declined"
    if not is_affirmative(human_text, pending.get("match_text") or pending.get("summary", "")):
        return False, "not_affirmative"
    return True, "ok"


def note_caller_utterance(call_id, text):
    """Hook for agent.py, called once per caller turn BEFORE the graph runs.
    If a proposal is pending and the caller clearly declines, discard it so a
    later 'we got disconnected' email (Feature 9) never reports a change the
    caller already said no to. Returns True if a pending action was discarded."""
    with _LOCK:
        rec = _PENDING.get(_key(call_id))
    if rec and is_decline(text) and not is_affirmative(
            text, rec.get("match_text") or rec.get("summary", "")):
        # Same-turn guard: the declining message must not be the one that
        # created the proposal ("don't cancel ... " in the original request is
        # the model's problem, not a decline of the proposal).
        if (rec.get("human_text") or "").strip() == (text or "").strip():
            return False
        resolve(call_id, "declined")
        return True
    return False


# ─────────────────────────────────────────────────────────────────────────────
#  Confirmation-email failures (so Feature 9 can retry them at call end)
# ─────────────────────────────────────────────────────────────────────────────
def note_confirmation_failure(call_id, appt, reason, error):
    with _LOCK:
        _CONFIRM_FAILURES.setdefault(_key(call_id), []).append(
            {"appt": dict(appt or {}), "reason": reason or "", "error": str(error or "")})


def clear_confirmation_failure(call_id, appointment_id):
    """A later attempt for this appointment succeeded -> drop its failure."""
    with _LOCK:
        lst = _CONFIRM_FAILURES.get(_key(call_id), [])
        _CONFIRM_FAILURES[_key(call_id)] = [
            f for f in lst if f["appt"].get("appointment_id") != appointment_id]


def confirmation_failures(call_id):
    with _LOCK:
        return [dict(f) for f in _CONFIRM_FAILURES.get(_key(call_id), [])]
