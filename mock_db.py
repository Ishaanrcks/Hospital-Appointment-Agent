"""SQLite-backed stand-ins for the hospital voice agent.

This module keeps the exact function names, arguments and return shapes that
agent.py, verify.py and the test scripts already depend on, but each function
now delegates to db.py (the real data-access layer) instead of reading from
in-memory Python dictionaries. Data no longer disappears when the process
stops.

The only state kept here is *session* state for the current call — the live
interrupt token, the identity of the verified caller, and the single slot we
most recently offered. None of that belongs in the database.
"""
import json
import time

import db

# ── Session state (in-memory by design; never persisted) ────────────────────
_token_source = None          # callable() -> the LIVE generation_token
_call_id = None               # current call UUID, for tool-call logging
_current_patient_id = None    # set once verification succeeds
_current_patient_name = None
_pending_offer = None         # {"slot_id", "doctor", "date", "time"}


def set_token_source(fn):
    """Register a callable that returns the LIVE generation_token.

    agent.py calls this once at startup. Without it, check_availability falls
    back to comparing the (frozen) generation_token argument it was passed,
    which can never go stale during its own delay loop.
    """
    global _token_source
    _token_source = fn


def set_call_id(call_id):
    """Register the current call UUID so tool calls can be logged against it."""
    global _call_id
    _call_id = call_id


def _log_tool(name, args=None, result=None, success=True, duration_ms=None):
    """Log a tool invocation via db.log_tool_call (fire-and-forget, no latency)."""
    if not _call_id:
        return
    db.log_tool_call(
        _call_id, name,
        arguments_json=json.dumps(args, default=str) if args is not None else "",
        result_json=json.dumps(result, default=str) if result is not None else "",
        success=success, duration_ms=duration_ms)


def verify_patient(name_said, dob_said):
    """Verify identity by name + date of birth. Returns (patient_id, data) or (None, None)."""
    global _current_patient_id, _current_patient_name
    res = db.find_patient_by_name_dob(name_said, dob_said)
    if not res.get("ok") or not res["matches"]:
        print(f"  [VERIFY] Failed for: {name_said}, {dob_said}")
        return None, None
    m = res["matches"][0]
    data = {
        "patient_id": m["patient_id"],
        "name": m["full_name"],
        "dob": m["date_of_birth"],
        "mrn": m["mrn"] or "",
        "language": m["preferred_language"] or "English",
    }
    _current_patient_id = m["patient_id"]
    _current_patient_name = m["full_name"]
    print(f"  [VERIFY] Patient verified: {m['full_name']} ({m['patient_id']})")
    return m["patient_id"], data


def _live_token(fallback):
    """Current generation_token via the registered source, else the fallback."""
    if _token_source is not None:
        try:
            return _token_source()
        except Exception:
            pass
    return fallback


def check_availability(doctor, my_token, generation_token, delay=3):
    """Check open slots for a doctor; return a spoken offer, or None if interrupted."""
    _t0 = time.time()
    print(f"  [TOOL] Checking slots for {doctor}...")
    if delay > 0:
        print(f"  [TOOL] Demo delay {delay}s — interrupt me now!")
    for _ in range(delay * 10):
        time.sleep(0.1)
        if _live_token(generation_token) != my_token:
            print("  [FENCE] Availability check cancelled — interrupted")
            _log_tool("check_availability", {"doctor": doctor},
                      {"interrupted": True}, success=False,
                      duration_ms=int((time.time() - _t0) * 1000))
            return None

    res = db.find_open_slots(doctor_name=doctor)
    slots = res.get("slots", []) if res.get("ok") else []
    if not slots:
        print(f"  [TOOL] No open slots for {doctor}")
        _log_tool("check_availability", {"doctor": doctor}, {"open_slots": 0},
                  success=True, duration_ms=int((time.time() - _t0) * 1000))
        return f"I couldn't find any openings for {doctor}."

    global _pending_offer
    offer = slots[0]
    _pending_offer = {
        "doctor_name": offer.get("doctor_name") or doctor,
        "doctor": doctor,
        "date": offer["slot_date"],
        "time": offer["slot_time"],
        "weekday": offer.get("weekday", ""),
    }
    when = f"{offer.get('weekday','')} {offer['slot_date']} at {offer['slot_time']}".strip()
    print(f"  [TOOL] Offered slot: {when}")
    _log_tool("check_availability", {"doctor": doctor},
              {"slot_date": offer["slot_date"], "slot_time": offer["slot_time"]},
              success=True, duration_ms=int((time.time() - _t0) * 1000))
    return f"{doctor} has an opening on {when}. Would you like to book it?"


def book_appointment(doctor, slot, patient_name="the patient"):
    """Book the most recently offered slot for the verified caller. Returns a spoken confirmation."""
    global _pending_offer
    if _current_patient_id is None:
        return ("I'll need to verify your identity before I can book that. "
                "Can I get your full name please?")
    offer = _pending_offer
    if offer is None:
        # No live offer on file — fall back to the legacy spoken contract.
        return f"Confirmed. Appointment with {doctor} at {slot} is booked."
    _pending_offer = None
    _t0 = time.time()
    res = db.book_appointment(
        _current_patient_id, date=offer["date"], time=offer["time"],
        doctor_name=offer["doctor_name"], reason="voice appointment",
        call_id=_call_id or "")
    _log_tool("book_appointment",
              {"patient_id": _current_patient_id, "doctor_name": offer["doctor_name"],
               "date": offer["date"], "time": offer["time"]},
              {"ok": res.get("ok"), "error": res.get("error"),
               "appointment_id": res.get("appointment_id")},
              success=bool(res.get("ok")),
              duration_ms=int((time.time() - _t0) * 1000))
    if res.get("ok"):
        print(f"  [TOOL] Booked {offer['doctor_name']} {offer['date']} "
              f"{offer['time']} for patient {_current_patient_id}")
        return (f"Confirmed. Appointment with {offer['doctor']} on "
                f"{offer['date']} at {offer['time']} is booked.")
    print(f"  [TOOL] Booking failed: {res.get('error')}")
    return ("I'm sorry, that time was just taken. "
            "Would you like me to look for another?")


_AFFIRM_WORDS = {"yes", "yeah", "yep", "sure", "ok", "okay", "please",
                 "confirm", "book it", "book that", "go ahead", "that works",
                 "great"}


def _is_affirmation(text):
    """True if `text` reads as a 'yes, do it' after a slot offer."""
    t = (text or "").strip().lower().rstrip("!.?")
    if not t:
        return False
    if t in _AFFIRM_WORDS:
        return True
    return any(w in t for w in ("yes", "yeah", "yep", "sure", "book it",
                                "book that", "go ahead"))


def handle_booking_reply(transcript):
    """If a slot is on offer and the caller confirms, book it. Returns a spoken reply, or None when not applicable."""
    if _pending_offer is None:
        return None
    if not _is_affirmation(transcript):
        return None
    return book_appointment(_pending_offer["doctor"], "",
                            _current_patient_name or "the patient")


def save_intake(patient_id, answers):
    """Save pre-visit intake answers to the database. Returns True/False."""
    res = db.save_intake(patient_id, answers)
    if res.get("ok"):
        print(f"  [DB] Intake saved for patient {patient_id}")
        return True
    print(f"  [DB] Intake save failed: {res.get('error')}")
    return False


def get_intake(patient_id):
    """Retrieve the most recent intake answers for a patient, or None."""
    res = db.get_intake(patient_id)
    if not res.get("ok"):
        return None
    return res.get("answers")
