"""LangGraph agent layer for the City Hospital voice agent.

This module replaces the linear prompt logic that used to live inside
agent.py's get_llm_response with a LangGraph graph: a deterministic emergency
bypass node, an LLM node (deepseek-chat) with database tools bound, and a
ToolNode that executes those tools.

Threading / streaming notes
---------------------------
* The graph is STATELESS between turns: agent.py passes the full message
  history (including prior ToolMessages, so a two-turn booking keeps the
  offered slot_id in context) into every invocation.
* stream_agent_response() uses graph.astream_events(version="v2") and checks a
  token fence on every event, so an interruption aborts immediately — exactly
  the fencing the old code did per token.
* Every tool takes plain typed args and returns a JSON string, so the LLM sees
  clean text and each tool is LangGraph/LangChain-ready.
"""
import asyncio
import datetime
import json
import os
import time
from typing import Annotated, Callable, Optional

from typing_extensions import NotRequired

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import InjectedState, ToolNode
from langgraph.types import Command

import db
import emergency
import hospital_config
import llm_providers
import mailer
import pending_actions


# ── State schema ────────────────────────────────────────────────────────────
class AgentState(MessagesState):
    """Graph state. `messages` (from MessagesState) uses add_messages append
    semantics so node outputs accumulate; the rest overwrite."""
    call_id: str
    patient_id: Optional[int]
    verified: bool
    active_intent: str
    context_block: str
    my_token: int          # live interrupt token, so web_search can fence itself
    # caller's language code ('en' | 'hi'); optional so existing callers that never
    # pass it (agent.py before Feature 8, older tests) keep validating
    language: NotRequired[Optional[str]]


# ── Session-level runtime values (set by agent.py once at startup) ─────────
_web_search_fn: Optional[Callable] = None


def set_web_search(fn):
    """Register agent.py's web_search(query, my_token) function as a graph tool."""
    global _web_search_fn
    _web_search_fn = fn


# The LIVE generation_token, so a tool can notice a barge-in *while it runs* and
# refuse to commit a write the caller has already moved on from (invariant 1).
# agent.py registers `lambda: generation_token`; tests register their own.
# None (the default) simply disables the extra write fence.
_token_getter: Optional[Callable] = None


def set_token_getter(fn):
    """Register a callable returning the live interrupt token (or None to clear)."""
    global _token_getter
    _token_getter = fn


# ── Per-call "bring your own API key" override ──────────────────────────────
# The web demo asks each visitor for their own LLM API key (server.py reads it
# off the websocket and calls configure_llm() before agent.run_session()
# compiles the graph for that call). Terminal mode never calls configure_llm,
# so _session_llm stays empty and _active_llm_target() falls back to
# DEEPSEEK_API_KEY from .env, unchanged from before.
_session_llm = {"provider": None, "api_key": None, "model": None}


def configure_llm(provider, api_key, model=None):
    """Point every LLM call this process makes at a visitor-supplied provider
    key for the current call. Never persisted — lives in memory only for the
    lifetime of the call that set it."""
    global _session_llm
    _session_llm = {"provider": provider, "api_key": api_key, "model": model}


def clear_llm():
    """Drop any visitor-supplied key and fall back to the host's own
    DEEPSEEK_API_KEY (terminal mode / no key supplied)."""
    configure_llm(None, None)


def _active_llm_target():
    """(base_url, api_key, model) for the LLM calls this process should make
    right now: the visitor's own key/provider if one was configured for this
    call, else the host's DeepSeek key from the environment."""
    if _session_llm.get("api_key"):
        base_url, model = llm_providers.resolve(
            _session_llm["provider"], _session_llm.get("model"))
        return base_url, _session_llm["api_key"], model
    return ("https://api.deepseek.com",
            os.environ.get("DEEPSEEK_API_KEY") or "sk-not-configured",
            "deepseek-chat")


def _env_true(name, default="false"):
    return os.environ.get(name, default).strip().lower() == "true"


def web_search_enabled():
    """Feature 1: the open-web search tool is NOT bound unless explicitly enabled."""
    return _env_true("ENABLE_WEB_SEARCH", "false")


def scope_guard_enabled():
    """Feature 1: the topical guardrail is on unless SCOPE_GUARD=false."""
    return _env_true("SCOPE_GUARD", "true")


def _demo_tool_delay_s():
    """Feature 5 (test-only): seconds to hold inside the confirm/write step so a
    barge-in can be injected deterministically. 0 == off (the normal case).
    DEMO_TOOL_DELAY_S wins; otherwise DEMO_MODE=true means 3s, like web_search."""
    raw = os.environ.get("DEMO_TOOL_DELAY_S", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 0.0
    return 3.0 if _env_true("DEMO_MODE", "false") else 0.0


# ── Base system prompt (context_block is appended per-call) ────────────────
BASE_SYSTEM_PROMPT = (
    "You are a helpful voice assistant for City Hospital. "
    "Keep every response SHORT — one or two spoken sentences. "
    "Never use bullet points, markdown, or lists. Speak naturally.\n"
    "TOOLS: use them to check availability, book/manage appointments, and look up "
    "clinical, billing, or capacity information.\n"
    "IDENTITY & NEW PATIENTS:\n"
    "- To act on an existing patient's records or appointments, first call "
    "verify_identity with their full name and date of birth. Ask for BOTH once, "
    "then call the tool — do not keep re-asking if you already have them.\n"
    "- If verify_identity finds no match, or the caller says they are new / not "
    "registered / a first-time caller, register them: collect their full name, "
    "date of birth, a phone number, AND an email address. Do NOT keep asking them "
    "to verify — register them instead. After register_patient succeeds they are "
    "set up and you can book for them.\n"
    "- USE WHAT YOU ALREADY HAVE: if the caller already gave a detail earlier in "
    "this call (for example a name or date of birth they stated while trying to "
    "verify), do NOT ask for it again — read the value you have back to confirm "
    "it ('I have your name as Rahul Sharma — is that right?') and continue.\n"
    "- CONFIRM THE NAME: before you call register_patient, say the caller's full "
    "name back to confirm it, the same way you confirm an email (below), and wait "
    "for a yes. Never register a name the caller has not confirmed.\n"
    "- If register_patient returns an 'email_status' or set_patient_email returns "
    "'invalid_email', tell the caller what you heard and ask them to spell the "
    "email out; then call the tool again.\n"
    "- Never ask for the same detail twice in a row.\n"
    "EMAIL ADDRESSES: callers say '@' as 'at' or 'at the rate', and '.' as 'dot' "
    "(e.g. 'sam dot fox at the rate gmail dot com' = sam.fox@gmail.com). Before "
    "you call register_patient or set_patient_email with an email, SAY IT BACK in "
    "full ('that's s-a-m dot f-o-x at gmail dot com — is that right?') and wait "
    "for the caller to confirm. Never save an email the caller has not confirmed.\n"
    "APPOINTMENTS: doctors have a recurring weekly schedule, so slots repeat "
    "(e.g. 'Dr. Patel, Mondays at 9 AM'). Call find_open_slots to get concrete "
    "options, offer them to the caller by weekday + time, then call "
    "book_appointment with the doctor's name, the date (YYYY-MM-DD) and the time "
    "(HH:MM) from that slot. To move an appointment use reschedule_appointment "
    "with a new date and time; to cancel one use cancel_appointment.\n"
    "CONFIRM BEFORE CHANGING: book_appointment, cancel_appointment and "
    "reschedule_appointment only PROPOSE a change — they do NOT save anything. "
    "When one returns pending=true, read its 'summary' back to the caller in one "
    "short sentence and ask them to say yes to confirm. Do NOT call "
    "confirm_pending_action in that same turn. Only when the caller's NEXT message "
    "is a clear yes, call confirm_pending_action. If they say no, or change "
    "anything (a different doctor, day or time), do NOT call it — propose the "
    "corrected change instead. Never tell the caller it is booked, cancelled or "
    "moved until confirm_pending_action has returned ok.\n"
    "CONFIRMATION EMAIL: right after confirm_pending_action succeeds for a booking, check the tool "
    "result's 'confirmation_email' field. If it says an email is being sent, tell "
    "the caller a confirmation is on its way. If it says no email is on file, ask "
    "for their email, confirm it back (see EMAIL ADDRESSES above), then call "
    "set_patient_email — the confirmation is sent as soon as that succeeds.\n"
    "DATE & TIME: you are told the current date/time and opening hours below. "
    "Resolve 'today'/'tomorrow'/'next Monday' against it. If a requested time is in "
    "the past or outside opening hours, say so and offer the next available slot.\n"
    "ESCALATION: if the caller asks for a person or a supervisor, seems very "
    "frustrated or confused, or has a request outside what you can help with, call "
    "escalate_to_human with a short reason (and a department name if relevant). You "
    "CANNOT actually transfer the call — tell the caller you've noted it for staff "
    "follow-up, and if the tool returns a department phone extension, give it to "
    "them as a direct number they can call right now. Never say 'transferring you "
    "now' or similar — you are not connecting them live.\n"
    "INSURANCE & DEPARTMENTS: use get_insurance_summary (requires a verified "
    "caller) to answer 'is this covered' questions — you can only confirm whether "
    "a policy is on file and currently active, not what procedures it covers; say "
    "so if asked something more specific. Use get_department_info for a "
    "department's floor or phone extension.\n"
    "SCOPE: you only help with City Hospital matters — appointments, departments "
    "and hours, bed availability, and the verified caller's own records, bills and "
    "insurance. Never give medical advice: no diagnoses, no medicine or dosage "
    "suggestions, nothing about what a symptom means — say you cannot advise on "
    "that and offer to book an appointment. Politely decline general-knowledge, "
    "news, sports, weather or other off-topic questions and offer hospital help "
    "instead."
)


def _msg_text(msg):
    """Extract plain text from a LangChain message (content may be str or blocks)."""
    if msg is None:
        return ""
    c = getattr(msg, "content", "") or ""
    if isinstance(c, str):
        return c
    parts = []
    for block in c:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return "".join(parts)


def _verified_gate(state):
    """Return a JSON error string if the caller isn't verified, else None."""
    if not state.get("verified") or not state.get("patient_id"):
        return json.dumps({
            "ok": False,
            "error": "verification_required",
            "message": "Ask the caller to verify their full name and date of birth first.",
        })
    return None


# ── Appointment-confirmation email ─────────────────────────────────────────
def _fire_confirmation(appt, reason="", call_id=""):
    """Send the confirmation email for a booked-appointment result dict.
    Returns a short status the LLM can relay to the caller."""
    email = (appt.get("patient_email") or "").strip()
    if not email or "@" not in email:
        return "no_email_on_file — ask the caller for their email, read it back, then call set_patient_email"
    if not mailer.is_configured():
        return "email not configured on this server — tell the caller it could not be emailed"
    subject, text_body, html_body = mailer.appointment_confirmation(
        patient_name=appt.get("patient_name", ""),
        doctor_name=appt.get("doctor_name", ""),
        department=appt.get("department", ""),
        slot_date=appt.get("slot_date", ""),
        slot_time=appt.get("slot_time", ""),
        weekday=appt.get("weekday", ""),
        appointment_id=appt.get("appointment_id"),
        reason=reason or "",
    )
    aid = appt.get("appointment_id")

    def _done(ok, err):
        if ok:
            db.mark_confirmation_sent(aid)
            pending_actions.clear_confirmation_failure(call_id, aid)
        elif err not in ("no valid recipient", "mail not configured"):
            # a genuine send failure: remember it so call-end can retry once
            pending_actions.note_confirmation_failure(call_id, appt, reason, err)

    mailer.send_async(email, subject, text_body, html_body, on_done=_done)
    return f"sending confirmation to {email}"


def _send_confirmation(appt, reason="", call_id=""):
    try:
        return _fire_confirmation(appt, reason, call_id)
    except Exception as exc:  # never break the booking
        print(f"  [MAIL] confirmation error: {exc}")
        return "confirmation email could not be queued"


def _send_pending_confirmation(patient_id, call_id=""):
    """After set_patient_email: send the confirmation for the caller's most recent
    booked appointment that has not had one sent yet."""
    try:
        res = db.get_patient_appointments(int(patient_id))
        appts = res.get("appointments", []) if res.get("ok") else []
        if not appts:
            return "email saved (no upcoming appointment to confirm)"
        summ = db.get_patient_summary(int(patient_id))
        p = summ.get("patient") if summ.get("ok") else {}
        a = appts[0]
        return _fire_confirmation({
            "patient_email": (p or {}).get("email"),
            "patient_name": (p or {}).get("full_name", ""),
            "doctor_name": a.get("doctor_name", ""),
            "department": "",
            "slot_date": a.get("slot_date", ""),
            "slot_time": a.get("slot_time", ""),
            "weekday": "",
            "appointment_id": a.get("appointment_id"),
        }, a.get("reason", "") or "", call_id)
    except Exception as exc:
        print(f"  [MAIL] pending-confirmation error: {exc}")
        return "email saved; confirmation could not be queued"


# ── Two-step (propose -> confirm) appointment changes (Feature 2) ───────────
def _latest_human(state):
    """(message id, text) of the caller's most recent message in graph state."""
    for m in reversed((state or {}).get("messages") or []):
        if isinstance(m, HumanMessage):
            return getattr(m, "id", None), _msg_text(m)
    return None, ""


def _clock12(hhmm):
    try:
        h, m = (int(x) for x in str(hhmm).split(":")[:2])
    except (ValueError, TypeError):
        return str(hhmm)
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _when_phrase(date_s, time_s):
    """'2026-10-22','14:30' -> 'Thursday 2026-10-22 at 2:30 PM'."""
    try:
        wd = hospital_config.WEEKDAY_NAMES[datetime.date.fromisoformat(date_s).weekday()]
    except (ValueError, TypeError):
        wd = ""
    return f"{wd + ' ' if wd else ''}{date_s} at {_clock12(time_s)}"


def _own_appointment(patient_id, appointment_id):
    """(appointment|None, error_json|None). The appointment must be on THIS
    verified caller's own record and still booked — db.cancel/reschedule do not
    check ownership themselves, so the proposal step does."""
    try:
        aid = int(appointment_id)
    except (TypeError, ValueError):
        return None, json.dumps({"ok": False, "error": "appointment_id is required"})
    res = db.get_patient_appointments(int(patient_id), include_past=True)
    if not res.get("ok"):
        return None, json.dumps({"ok": False, "error": "lookup_failed",
                                 "message": "Could not look up the caller's appointments."})
    for a in res.get("appointments", []):
        if a.get("appointment_id") == aid:
            if a.get("status") != "booked":
                return None, json.dumps({"ok": False, "error": "not_booked",
                                         "status": a.get("status"), "appointment_id": aid})
            return a, None
    return None, json.dumps({"ok": False, "error": "appointment_not_found",
                             "appointment_id": aid,
                             "message": "That appointment is not on this caller's record."})


def _slot_check(date, time_):
    """(date, time, error_json|None): normalise + past/opening-hours check, no write."""
    try:
        d, t, err = db._slot_guard(date, time_)
    except Exception:  # never let the pre-check itself break a booking
        return date, time_, None
    if err:
        return d, t, json.dumps({"ok": False, **err, "date": d, "time": t})
    return d, t, None


def _propose_action(state, action, params, summary, match_extra=""):
    """Record a pending change (NO database write) and tell the LLM to read it back."""
    hid, htext = _latest_human(state)
    pending_actions.propose(
        state.get("call_id"), action, params, summary, state.get("patient_id"),
        human_id=hid, human_text=htext,
        match_text=(summary + " " + match_extra).strip())
    return json.dumps({
        "ok": True, "pending": True, "needs_confirmation": True,
        "action": action, "summary": summary,
        "instruction": ("NOTHING HAS BEEN CHANGED YET. Read the summary back to the "
                        "caller in one short sentence and ask them to say yes to "
                        "confirm. Do not call confirm_pending_action until the "
                        "caller's NEXT message is a clear yes."),
    })


def _interrupted(state):
    """True if the caller barged in since this turn began (live token moved)."""
    getter = _token_getter
    mine = (state or {}).get("my_token")
    if getter is None or mine is None:
        return False
    try:
        return getter() != mine
    except Exception:
        return False


def _hold_for_demo_delay(state):
    """Optional test-only delay (DEMO_TOOL_DELAY_S) that polls the fence, then a
    final fence check right before the write. True == interrupted, do not write."""
    delay = _demo_tool_delay_s()
    if delay > 0:
        print(f"  [TOOL] Demo delay {delay:.1f}s before committing — interrupt me now!")
        end = time.time() + delay
        while time.time() < end:
            if _interrupted(state):
                print("  [FENCE] Write cancelled — interrupted before commit")
                return True
            time.sleep(0.05)
    if _interrupted(state):
        print("  [FENCE] Write cancelled — interrupted before commit")
        return True
    return False


def _execute_pending(pend, state):
    """Perform the stored change. Same db calls (and result shapes) the tools
    used to make directly — only WHEN they run has changed."""
    p = pend["params"]
    pid = state["patient_id"]
    cid = state.get("call_id")
    action = pend["action"]
    if action == "book":
        res = db.book_appointment(pid, date=p["date"], time=p["time"],
                                  doctor_name=p["doctor_name"],
                                  reason=p.get("reason", ""), call_id=cid)
        if res.get("ok"):
            res["confirmation_email"] = _send_confirmation(res, p.get("reason", ""), cid or "")
    elif action == "cancel":
        res = db.cancel_appointment(p["appointment_id"], call_id=cid, patient_id=pid)
    elif action == "reschedule":
        res = db.reschedule_appointment(p["appointment_id"], new_date=p["new_date"],
                                        new_time=p["new_time"], call_id=cid, patient_id=pid)
    else:
        res = {"ok": False, "error": f"unknown pending action {action!r}"}
    if res.get("ok"):
        res["confirmed"] = True
        res["action"] = action
    return res


_NOT_CONFIRMED_MSG = {
    "no_pending": "There is nothing waiting for confirmation. Propose the change first.",
    "expired": "That proposal expired. Propose the change again and ask the caller to confirm.",
    "wrong_patient": "The pending change belongs to a different patient. Nothing was changed.",
    "same_turn": ("The caller has not answered yet. Read the proposal back, ask for "
                  "a yes, and wait for their next message."),
    "declined": "The caller declined. Nothing was changed. Acknowledge and offer other help.",
    "not_affirmative": ("The caller's latest message was not a clear yes. Nothing was "
                        "changed. Ask them once more to say yes or no."),
}


# ── Tools ───────────────────────────────────────────────────────────────────
def build_tools():
    """Convert the db.py data-access catalogue into LangChain structured tools.

    Patient-scoped tools read `patient_id` / `call_id` from graph state via
    InjectedState and refuse to run until the caller is verified.
    """
    tools = []

    # ---- public (no verified gate) ----------------------------------------
    @tool
    def find_open_slots(doctor_name: str = "", specialty: str = "", date: str = "",
                        days_ahead: int = 14, limit: int = 5) -> str:
        """List bookable appointment slots over the coming days (projected from each doctor's weekly schedule; past / out-of-hours / already-booked times are excluded). Filter by doctor name, specialty, or a specific date (YYYY-MM-DD)."""
        return json.dumps(db.find_open_slots(doctor_name=doctor_name, specialty=specialty,
                                             date=date, days_ahead=days_ahead, limit=limit))

    @tool
    def get_bed_availability(ward_name: str = "") -> str:
        """Report current bed vacancy per ward (counted live, never stored)."""
        return json.dumps(db.get_bed_availability(ward_name=ward_name))

    @tool
    def get_current_datetime() -> str:
        """Return today's date, the day of week, the current time, and whether the hospital is open right now."""
        return json.dumps(db.get_current_datetime())

    @tool
    def verify_identity(full_name: str, date_of_birth: str,
                        tool_call_id: Annotated[str, InjectedToolCallId],
                        state: Annotated[AgentState, InjectedState] = None) -> Command:
        """Verify an existing patient by full name and date of birth (YYYY-MM-DD). Unlocks their records for this call on an exact single match."""
        res = db.find_patient_by_name_dob(full_name, date_of_birth)
        matches = res.get("matches", []) if res.get("ok") else []
        if len(matches) == 1:
            pid = matches[0]["patient_id"]
            if (state or {}).get("call_id"):
                db.set_call_patient(state["call_id"], pid, verified=True)
            payload = {"ok": True, "verified": True, "patient_id": pid,
                       "full_name": matches[0]["full_name"]}
            return Command(update={
                "verified": True, "patient_id": pid,
                "messages": [ToolMessage(content=json.dumps(payload),
                                         tool_call_id=tool_call_id)],
            })
        payload = {"ok": True, "verified": False,
                   "matches": len(matches),
                   "message": ("No exact match. If the caller is new, use "
                               "register_patient instead of asking again.")}
        return Command(update={"messages": [
            ToolMessage(content=json.dumps(payload), tool_call_id=tool_call_id)]})

    @tool
    def register_patient(full_name: str, date_of_birth: str, phone: str = "",
                         email: str = "", preferred_language: str = "English",
                         tool_call_id: Annotated[str, InjectedToolCallId] = "",
                         state: Annotated[AgentState, InjectedState] = None) -> Command:
        """Register a brand-new patient. Collect full name, date of birth, a phone number, and an email address (read the email back to confirm the spelling). Use when the caller is not already in the system; sets them up so you can book for them and email their confirmation."""
        cid = (state or {}).get("call_id", "")
        res = db.register_patient(full_name, date_of_birth, phone=phone, email=email,
                                  preferred_language=preferred_language, call_id=cid)
        if not res.get("ok"):
            return Command(update={"messages": [
                ToolMessage(content=json.dumps(res), tool_call_id=tool_call_id)]})
        pid = res["patient_id"]
        return Command(update={
            "verified": True, "patient_id": pid,
            "messages": [ToolMessage(content=json.dumps(res),
                                     tool_call_id=tool_call_id)],
        })

    @tool
    def find_patients_by_phone(phone: str) -> str:
        """List patients linked to a phone number (a hint only, never proof of identity)."""
        return json.dumps(db.find_patients_by_phone(phone))

    @tool
    def web_search(query: str,
                   state: Annotated[AgentState, InjectedState] = None) -> str:
        """Search the web for current, up-to-date information."""
        if _web_search_fn is None:
            return json.dumps({"ok": False, "error": "web search is not configured"})
        my_token = (state or {}).get("my_token", 0)
        try:
            result = _web_search_fn(query, my_token)
        except Exception as exc:  # never let a tool crash the graph
            return json.dumps({"ok": False, "error": f"web search failed: {exc}"})
        return result if result is not None else "Web search was interrupted."

    @tool
    def get_department_info(name: str = "") -> str:
        """Look up a hospital department's floor and phone extension by name; leave name blank to list all departments."""
        return json.dumps(db.get_department_info(name=name))

    @tool
    def escalate_to_human(reason: str = "", department_name: str = "",
                          state: Annotated[AgentState, InjectedState] = None) -> str:
        """Log a request to speak with hospital staff instead of continuing with the voice agent, optionally naming a department. Returns that department's phone extension (if resolved) so you can tell the caller how to reach a person directly — this does NOT perform a live call transfer. Use whenever the caller asks for a person, a supervisor, is very frustrated, or has a request outside what you can help with. Works even if the caller isn't verified."""
        st = state or {}
        return json.dumps(db.escalate_to_human(
            call_id=st.get("call_id", ""), reason=reason,
            department_name=department_name, patient_id=st.get("patient_id") or 0))

    tools += [find_open_slots, get_bed_availability, get_current_datetime,
              verify_identity, register_patient, find_patients_by_phone]
    if web_search_enabled():          # Feature 1: off by default (open-web hole)
        tools.append(web_search)
    tools += [get_department_info, escalate_to_human]

    # ---- patient-scoped (verified gate) -----------------------------------
    @tool
    def book_appointment(doctor_name: str, date: str, time: str, reason: str = "",
                         state: Annotated[AgentState, InjectedState] = None) -> str:
        """PROPOSE an appointment for the verified caller with a doctor on a date (YYYY-MM-DD) and time (HH:MM), taken from find_open_slots. This does NOT book anything: it returns a summary to read back to the caller. Only after the caller's next message is a clear yes, call confirm_pending_action to actually book it (a confirmation email is then sent automatically if their email is on file). Requires a verified patient."""
        gate = _verified_gate(state)
        if gate:
            return gate
        d, t, err = _slot_check(date, time)
        if err:
            return err
        summary = (f"book an appointment with {doctor_name} on {_when_phrase(d, t)}"
                   + (f" for {reason.strip()}" if (reason or "").strip() else ""))
        return _propose_action(
            state, "book",
            {"doctor_name": doctor_name, "date": d, "time": t, "reason": reason or ""},
            summary, match_extra=pending_actions.time_words(t))

    @tool
    def set_patient_email(email: str,
                          state: Annotated[AgentState, InjectedState] = None) -> str:
        """Save the caller's email address so the appointment confirmation can be sent. Read the address back to the caller to confirm the spelling BEFORE calling this."""
        gate = _verified_gate(state)
        if gate:
            return gate
        res = db.set_patient_email(state["patient_id"], email)
        if res.get("ok"):
            res["confirmation_email"] = _send_pending_confirmation(
                state["patient_id"], state.get("call_id") or "")
        return json.dumps(res)

    @tool
    def cancel_appointment(appointment_id: int,
                           state: Annotated[AgentState, InjectedState] = None) -> str:
        """PROPOSE cancelling one of the caller's booked appointments. This does NOT cancel anything: it returns a summary to read back to the caller. Only after the caller's next message is a clear yes, call confirm_pending_action to actually cancel (the doctor / date / time then becomes free again)."""
        gate = _verified_gate(state)
        if gate:
            return gate
        appt, err = _own_appointment(state["patient_id"], appointment_id)
        if err:
            return err
        summary = (f"cancel your appointment with {appt.get('doctor_name', 'the doctor')} "
                   f"on {_when_phrase(appt.get('slot_date', ''), appt.get('slot_time', ''))}")
        return _propose_action(
            state, "cancel", {"appointment_id": int(appointment_id)}, summary,
            match_extra=pending_actions.time_words(appt.get("slot_time", "")))

    @tool
    def reschedule_appointment(appointment_id: int, new_date: str, new_time: str,
                               state: Annotated[AgentState, InjectedState] = None) -> str:
        """PROPOSE moving one of the caller's booked appointments to a new date (YYYY-MM-DD) and time (HH:MM) with the same doctor. This does NOT move anything: it returns a summary to read back to the caller. Only after the caller's next message is a clear yes, call confirm_pending_action to actually move it."""
        gate = _verified_gate(state)
        if gate:
            return gate
        appt, err = _own_appointment(state["patient_id"], appointment_id)
        if err:
            return err
        d, t, err = _slot_check(new_date, new_time)
        if err:
            return err
        summary = (f"move your appointment with {appt.get('doctor_name', 'the doctor')} "
                   f"from {_when_phrase(appt.get('slot_date', ''), appt.get('slot_time', ''))} "
                   f"to {_when_phrase(d, t)}")
        return _propose_action(
            state, "reschedule",
            {"appointment_id": int(appointment_id), "new_date": d, "new_time": t},
            summary,
            match_extra=(pending_actions.time_words(t) + " "
                         + pending_actions.time_words(appt.get("slot_time", ""))))

    @tool
    def confirm_pending_action(state: Annotated[AgentState, InjectedState] = None) -> str:
        """Carry out the booking / cancellation / reschedule that was PROPOSED earlier in this call. Call this ONLY when the caller's latest message is a clear yes to the proposal you just read back. It refuses (and changes nothing) if the caller has not yet answered, said no, or changed anything."""
        gate = _verified_gate(state)
        if gate:
            return gate
        cid = state.get("call_id")
        pend = pending_actions.get(cid)
        hid, htext = _latest_human(state)
        ok, why = pending_actions.check_confirmable(pend, state["patient_id"], hid, htext)
        if not ok:
            if why in ("declined", "expired"):
                pending_actions.resolve(cid, why)
            return json.dumps({"ok": False, "error": "not_confirmed", "reason": why,
                               "message": _NOT_CONFIRMED_MSG.get(why, "Nothing was changed.")})
        if _hold_for_demo_delay(state):
            # caller barged in: do NOT commit; keep the proposal so the caller's
            # corrected request can supersede it.
            return json.dumps({"ok": False, "error": "interrupted",
                               "message": "The caller interrupted. Nothing was changed."})
        res = _execute_pending(pend, state)
        pending_actions.resolve(cid, "executed" if res.get("ok") else "failed")
        return json.dumps(res)

    @tool
    def get_patient_appointments(include_past: bool = False,
                                 state: Annotated[AgentState, InjectedState] = None) -> str:
        """List the caller's appointments (upcoming by default)."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_patient_appointments(state["patient_id"], include_past=include_past))

    @tool
    def get_releasable_results(state: Annotated[AgentState, InjectedState] = None) -> str:
        """Return lab results the caller may be told (reviewed + not critical)."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_releasable_results(state["patient_id"]))

    @tool
    def get_prescriptions(active_only: bool = True,
                          state: Annotated[AgentState, InjectedState] = None) -> str:
        """List the caller's prescriptions with dose, frequency, and refills."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_prescriptions(state["patient_id"], active_only=active_only))

    @tool
    def request_refill(prescription_id: int,
                       state: Annotated[AgentState, InjectedState] = None) -> str:
        """Flag a prescription for a refill request (does not dispense)."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.request_refill(prescription_id, call_id=state.get("call_id")))

    @tool
    def get_outstanding_balance(state: Annotated[AgentState, InjectedState] = None) -> str:
        """Report the caller's total outstanding balance across unpaid bills."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_outstanding_balance(state["patient_id"]))

    @tool
    def get_bill_detail(bill_id: int, state: Annotated[AgentState, InjectedState] = None) -> str:
        """Break down one bill into line items, payments, and remaining balance."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_bill_detail(bill_id))

    @tool
    def get_active_conditions(state: Annotated[AgentState, InjectedState] = None) -> str:
        """List the caller's active medical conditions (staff-entered only)."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_active_conditions(state["patient_id"]))

    @tool
    def get_allergies(state: Annotated[AgentState, InjectedState] = None) -> str:
        """List the caller's recorded allergies with severity."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_allergies(state["patient_id"]))

    @tool
    def get_patient_summary(state: Annotated[AgentState, InjectedState] = None) -> str:
        """One-call snapshot of the caller: demographics, conditions, allergies, meds, next appointment, balance."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_patient_summary(state["patient_id"]))

    @tool
    def get_insurance_summary(state: Annotated[AgentState, InjectedState] = None) -> str:
        """List the caller's insurance policies on file (provider, member ID, plan, coverage dates) and whether each is currently active. Can only confirm a policy is on file and active — not what specific procedures it covers."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.get_insurance_summary(state["patient_id"]))

    @tool
    def search_past_calls(query: str, limit: int = 5,
                          state: Annotated[AgentState, InjectedState] = None) -> str:
        """Full-text search across the caller's past call transcripts."""
        gate = _verified_gate(state)
        if gate:
            return gate
        return json.dumps(db.search_past_calls(query, patient_id=state["patient_id"], limit=limit))

    tools += [book_appointment, set_patient_email,
              cancel_appointment, reschedule_appointment, confirm_pending_action,
              get_patient_appointments, get_releasable_results, get_prescriptions,
              request_refill, get_outstanding_balance, get_bill_detail,
              get_active_conditions, get_allergies, get_patient_summary,
              get_insurance_summary,
              search_past_calls]

    return tools


# ── Nodes ───────────────────────────────────────────────────────────────────
def emergency_node(state):
    """Deterministic emergency bypass: scan the latest caller message, log it,
    and short-circuit the LLM with the 911/urgent response when triggered."""
    msgs = state.get("messages") or []
    last_text = _msg_text(msgs[-1] if msgs else None)
    try:
        level, response = emergency.check_emergency(last_text)
    except Exception:
        level, response = 0, None
    if level > 0:
        trigger_kw = next((k for k in emergency.EMERGENCY_KEYWORDS[level]
                           if k in last_text.lower()), "")
        try:
            db.log_emergency_case(
                state.get("call_id"), level,
                trigger_keyword=trigger_kw,
                transcript_excerpt=last_text,
                patient_id=state.get("patient_id") or 0,
                action_advised=response,
            )
        except Exception as exc:
            print(f"  [GRAPH] emergency log skipped: {exc}")
        return {"active_intent": f"emergency_l{level}",
                "messages": [AIMessage(content=response)]}
    return {"active_intent": state.get("active_intent", "general")}


def _route_after_emergency(state):
    return "end" if str(state.get("active_intent", "")).startswith("emergency") else "agent"


# ── Topical guardrail / scope node (Feature 1) ─────────────────────────────
# Runs AFTER the emergency node (invariant 8: emergencies are never scope-blocked)
# and BEFORE the agent. medical_advice / out_of_scope get a fixed spoken redirect
# and never reach the LLM, the tools, or web search.
SCOPE_IN, SCOPE_ADVICE, SCOPE_OUT = "in_scope", "medical_advice", "out_of_scope"

SCOPE_REFUSALS = {
    SCOPE_ADVICE: {
        "en": ("I'm sorry, I can't give medical advice over the phone. I can book "
               "you an appointment with a doctor if you'd like."),
        "hi": ("माफ़ कीजिए, मैं फ़ोन पर चिकित्सा सलाह नहीं दे सकती। अगर आप चाहें तो "
               "मैं डॉक्टर के साथ अपॉइंटमेंट बुक कर सकती हूँ।"),
    },
    SCOPE_OUT: {
        "en": ("I can only help with City Hospital matters, like appointments, "
               "departments, and your own records. Is there something like that "
               "I can help you with?"),
        "hi": ("मैं सिर्फ़ सिटी हॉस्पिटल से जुड़े मामलों में मदद कर सकती हूँ, जैसे "
               "अपॉइंटमेंट, विभाग और आपके अपने रिकॉर्ड। क्या ऐसी कोई मदद चाहिए?"),
    },
}

_SCOPE_SYSTEM = (
    "You are a strict router for a hospital's phone assistant. Reply with exactly "
    "ONE word and nothing else:\n"
    "HOSPITAL - anything about this hospital: booking, cancelling or moving "
    "appointments, doctors, departments, opening hours, beds, billing, insurance, "
    "the caller's own records (prescriptions, results, allergies), identity details "
    "(name, date of birth, phone, email), registering as a new patient, asking for "
    "a person, or a short reply (yes, no, a time, a day, a name, a date, a spelled "
    "email) that answers the assistant's last question.\n"
    "ADVICE - asking what medicine, dose or treatment to take, what a symptom "
    "means, for a diagnosis, whether something is dangerous, drug interactions, or "
    "any other personal medical advice.\n"
    "OTHER - anything unrelated to the hospital: sports, news, weather, trivia, "
    "jokes, coding, politics, shopping, general knowledge.\n"
    "If the message mixes a hospital request with something else, answer HOSPITAL. "
    "If unsure, answer HOSPITAL."
)

# one-word / two-word conversational replies never need a model call
_TRIVIAL_ACKS = {
    "yes", "yeah", "yep", "yup", "no", "nope", "nah", "ok", "okay", "sure",
    "please", "thanks", "thank", "you", "correct", "right", "go", "ahead",
    "that", "is", "thats", "that's", "fine", "alright", "great", "perfect",
    "hello", "hi", "hey", "sorry", "pardon", "again", "repeat", "it",
}


def _scope_label_from_text(text):
    t = (text or "").strip().upper()
    if t.startswith("ADV"):
        return SCOPE_ADVICE
    if t.startswith("OTH") or t.startswith("OUT"):
        return SCOPE_OUT
    if t.startswith("HOS") or t.startswith("IN"):
        return SCOPE_IN
    return None


def _scope_context(state, latest):
    """A few recent turns (no tool JSON) so 'yes' / 'Thursday' / 'Rahul Sharma'
    are judged as answers to the assistant's last question, not in isolation."""
    lines = []
    for m in (state.get("messages") or [])[:-1][-6:]:
        if isinstance(m, ToolMessage):
            continue
        txt = _msg_text(m).strip()
        if not txt:
            continue
        who = "Caller" if isinstance(m, HumanMessage) else "Assistant"
        lines.append(f"{who}: {txt}")
    ctx = "\n".join(lines) if lines else "(start of call)"
    return f"Recent conversation:\n{ctx}\n\nLatest caller message: {latest}"


def classify_scope(scope_llm, state):
    """Return SCOPE_IN / SCOPE_ADVICE / SCOPE_OUT for the caller's latest message.
    Fails OPEN (SCOPE_IN) on any error or unparseable label — like is_real_speech,
    it must never swallow a real caller because a classifier hiccuped."""
    msgs = state.get("messages") or []
    last = msgs[-1] if msgs else None
    latest = _msg_text(last).strip()
    if not latest:
        return SCOPE_IN
    words = [w for w in latest.lower().replace(".", " ").replace(",", " ").split() if w]
    if words and len(words) <= 3 and all(w.strip("?!") in _TRIVIAL_ACKS for w in words):
        return SCOPE_IN
    if scope_llm is None:
        return SCOPE_IN
    try:
        resp = scope_llm.invoke([SystemMessage(content=_SCOPE_SYSTEM),
                                 HumanMessage(content=_scope_context(state, latest))])
        label = _scope_label_from_text(_msg_text(resp))
    except Exception as exc:
        print(f"  [SCOPE] classifier error: {exc} — defaulting to in_scope")
        return SCOPE_IN
    print(f"  [SCOPE] \"{latest[:80]}\" -> {label or 'unparseable (in_scope)'}")
    return label or SCOPE_IN


def _make_scope_node(scope_llm):
    def scope_node(state):
        label = classify_scope(scope_llm, state)
        if label == SCOPE_IN:
            return {"active_intent": state.get("active_intent", "general")}
        lang = (state.get("language") or "en")
        text = SCOPE_REFUSALS[label].get(lang) or SCOPE_REFUSALS[label]["en"]
        return {"active_intent": label, "messages": [AIMessage(content=text)]}
    return scope_node


def _route_after_scope(state):
    return "end" if state.get("active_intent") in (SCOPE_ADVICE, SCOPE_OUT) else "agent"


def _route_after_agent(state):
    last = state["messages"][-1] if state["messages"] else None
    return "tools" if getattr(last, "tool_calls", None) else "end"


# ── Graph construction ──────────────────────────────────────────────────────
_GRAPH = None


def _build_llm():
    base_url, api_key, model = _active_llm_target()
    # A placeholder key (the env-fallback branch of _active_llm_target) keeps
    # ChatOpenAI from raising at construction when no key is configured at
    # all; the first real call then fails, which run_agent surfaces as a
    # non-fatal error instead of a startup crash.
    return ChatOpenAI(
        model=model,
        base_url=base_url,
        api_key=api_key,
        streaming=True,
        temperature=0.7,
        max_tokens=150,
    )


def _build_scope_llm():
    """One cheap, deterministic, non-streaming call that returns a label."""
    base_url, api_key, model = _active_llm_target()
    return ChatOpenAI(
        model=model,
        base_url=base_url,
        api_key=api_key,
        streaming=False,
        # the classifier's label must never be treated as spoken text by the
        # astream_events loop in stream_agent_response
        disable_streaming=True,
        temperature=0,
        max_tokens=3,
    )


def _make_agent_node(llm_with_tools):
    def agent_node(state):
        system = BASE_SYSTEM_PROMPT
        try:
            system += "\n\n" + hospital_config.now_context()
        except Exception:
            pass
        if state.get("context_block"):
            system += "\n\n" + state["context_block"]
        messages = [SystemMessage(content=system)] + list(state["messages"])
        response = llm_with_tools.invoke(messages)
        return {"messages": [response]}
    return agent_node


def _make_tools_node(tools):
    """A ToolNode that also records every tool invocation into call_tool_calls."""
    inner = ToolNode(tools)

    def tools_node(state):
        last = state["messages"][-1] if state["messages"] else None
        calls = getattr(last, "tool_calls", None) or []
        t0 = time.time()
        update = inner.invoke(state)
        # Tool-call logging must never break the graph.
        try:
            msgs = update.get("messages", []) if isinstance(update, dict) else []
            for i, tc in enumerate(calls):
                tm = msgs[i] if i < len(msgs) else None
                content = getattr(tm, "content", "") if tm is not None else ""
                success = True
                try:
                    parsed = json.loads(content) if isinstance(content, str) else None
                    if isinstance(parsed, dict) and parsed.get("ok") is False:
                        success = False
                except (ValueError, TypeError):
                    pass
                db.log_tool_call(
                    state.get("call_id"), tc.get("name"),
                    arguments_json=json.dumps(tc.get("args", {}), default=str),
                    result_json=json.dumps({"content": str(content)[:2000]}, default=str),
                    success=success, duration_ms=int((time.time() - t0) * 1000))
        except Exception as exc:
            print(f"  [GRAPH] tool-call logging skipped: {exc}")
        return update
    return tools_node


def compile(llm=None, tools=None, scope_llm=None):
    """Build and return the executable compiled graph. Override llm/tools/scope_llm
    for tests. When a test injects `llm` but no `scope_llm`, the scope classifier
    is skipped (no network call is ever made on a test's behalf)."""
    global _GRAPH
    injected = llm is not None
    llm = llm or _build_llm()
    if scope_llm is None and not injected and scope_guard_enabled():
        scope_llm = _build_scope_llm()
    if not scope_guard_enabled():
        scope_llm = None
    tools = tools if tools is not None else build_tools()
    try:
        llm_with_tools = llm.bind_tools(tools)
    except NotImplementedError:
        # Test/fake chat models don't implement bind_tools; use them as-is (they
        # return fixed messages with tool_calls, which the graph still routes on).
        llm_with_tools = llm

    workflow = StateGraph(AgentState)
    workflow.add_node("emergency", emergency_node)
    workflow.add_node("scope", _make_scope_node(scope_llm))
    workflow.add_node("agent", _make_agent_node(llm_with_tools))
    workflow.add_node("tools", _make_tools_node(tools))

    workflow.add_edge(START, "emergency")
    # emergency -> scope -> agent. The emergency check stays FIRST; a scope
    # refusal ends the turn with a fixed AIMessage (never reaches the LLM/tools).
    workflow.add_conditional_edges("emergency", _route_after_emergency,
                                   {"end": END, "agent": "scope"})
    workflow.add_conditional_edges("scope", _route_after_scope,
                                   {"end": END, "agent": "agent"})
    workflow.add_conditional_edges("agent", _route_after_agent,
                                   {"tools": "tools", "end": END})
    workflow.add_edge("tools", "agent")

    _GRAPH = workflow.compile()
    return _GRAPH


# ── Streaming runner ────────────────────────────────────────────────────────
async def stream_agent_response(state, my_token, generation_token_getter):
    """Stream the agent's answer via astream_events(v2), aborting on fence breach.

    Returns a dict:
      {"interrupted": True}
      {"interrupted": False, "text": ..., "intent": ..., "emergency": bool,
       "messages": [...], "failed": bool}
    `messages` is the FINAL message history (including ToolMessages), so the
    caller can persist it and carry tool results (e.g. the offered slot_id)
    into the next turn. `failed` is True only when the graph itself broke
    (e.g. the LLM API errored) AND we ended up with no usable answer — the
    caller uses this to distinguish "genuine outage" from "model said
    nothing this turn", which should NOT end the call.
    """
    if _GRAPH is None:
        compile()
    parts = []
    final_state = {}
    hit_exception = False
    try:
        async for event in _GRAPH.astream_events(state, version="v2"):
            if generation_token_getter() != my_token:
                return {"interrupted": True}
            ev = event.get("event")
            if ev == "on_chat_model_stream":
                # never let the scope classifier's one-word label leak into speech
                node = (event.get("metadata") or {}).get("langgraph_node")
                if node not in (None, "agent"):
                    continue
                chunk = event.get("data", {}).get("chunk")
                content = getattr(chunk, "content", "") if chunk else ""
                if content:
                    parts.append(content)
            elif ev == "on_chain_end":
                # The LAST on_chain_end carrying a dict with "messages" is the
                # root graph's final state — capture it by shape, not by name.
                out = event.get("data", {}).get("output")
                if isinstance(out, dict) and "messages" in out:
                    final_state = out
    except Exception as exc:
        print(f"  [GRAPH] stream error: {exc}")
        hit_exception = True
        # fall through with whatever we streamed so far

    intent = final_state.get("active_intent", "general")
    # Messages produced THIS turn, if the graph finished and emitted its final
    # state. If it didn't (e.g. the LLM API errored mid-stream) this is empty —
    # we must NOT fall back to the prior-turn history for the spoken answer, or
    # we'd re-speak the agent's PREVIOUS reply as if it were new.
    new_messages = final_state.get("messages") or []
    # The spoken answer is the LAST assistant message that has no tool_calls —
    # NOT the whole token stream, which also contains any "let me book that..."
    # narration the model emitted *before* each tool call. Only this turn's
    # new messages are considered.
    text = ""
    for m in reversed(new_messages):
        if isinstance(m, AIMessage) and not getattr(m, "tool_calls", None):
            text = _msg_text(m).strip()
            break
    if not text:                       # streaming/emergency fallback
        text = "".join(parts).strip()
    # Persist the new history when we have it; otherwise keep the prior history
    # intact (for the NEXT turn) WITHOUT letting it supply this turn's text.
    messages = new_messages or list(state.get("messages", []))
    return {"interrupted": False, "text": text, "intent": intent,
            "emergency": str(intent).startswith("emergency"),
            "messages": list(messages),
            # so agent.py can sync its own verification state if a tool
            # (verify_identity / register_patient) attached a patient this turn
            "verified": bool(final_state.get("verified", state.get("verified"))),
            "patient_id": final_state.get("patient_id", state.get("patient_id")),
            # a genuine failure only if it broke AND left us with nothing to say
            "failed": hit_exception and not text}


def run_agent(state, my_token, generation_token_getter):
    """Sync wrapper around stream_agent_response for agent.py's synchronous code."""
    state = dict(state)
    state.setdefault("my_token", my_token)
    try:
        return asyncio.run(stream_agent_response(state, my_token, generation_token_getter))
    except Exception as exc:
        print(f"  [GRAPH] run_agent error: {exc}")
        return {"interrupted": False, "text": "", "intent": "general",
                "emergency": False, "messages": list(state.get("messages", [])),
                "verified": state.get("verified"), "patient_id": state.get("patient_id"),
                "failed": True}
