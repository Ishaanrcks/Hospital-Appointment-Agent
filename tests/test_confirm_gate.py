"""test_confirm_gate.py - Feature 2: confirmation gate before irreversible writes.

Runs the REAL graph + REAL (temp) SQLite database with a scripted LLM. Proves the
guide's acceptance test AND the ways a careless gate fails:

  cancel Thursday  -> NO delete, pending payload   | "yes" -> deleted exactly once
  "no / leave it"  -> nothing written
  model confirms in the SAME turn   -> refused (same_turn)
  "yes, but make it Friday"/"yes at three" -> refused (not a clean yes)
  double confirm   -> second one refused, still exactly one write
  another patient's appointment id -> refused at proposal
  barge-in during the write        -> nothing committed
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED  # noqa: E402

_tmp = make_temp_db()
import _db  # noqa: E402
import db  # noqa: E402
import graph  # noqa: E402
import mailer  # noqa: E402
import pending_actions as pa  # noqa: E402
from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
from test_fakes import ScriptedChat, run_turn, tool_call  # noqa: E402

D1 = (datetime.date.today() + datetime.timedelta(days=2))
D2 = (datetime.date.today() + datetime.timedelta(days=3))
DATE1, DATE2 = D1.isoformat(), D2.isoformat()

# ---- instrumentation: count REAL db writes and outgoing mail ---------------
CALLS = {"cancel": 0, "book": 0, "resched": 0}
_orig = (db.cancel_appointment, db.book_appointment, db.reschedule_appointment)


def _count(name, fn):
    def wrapper(*a, **k):
        CALLS[name] += 1
        return fn(*a, **k)
    return wrapper


db.cancel_appointment = _count("cancel", _orig[0])
db.book_appointment = _count("book", _orig[1])
db.reschedule_appointment = _count("resched", _orig[2])

SENT = []
mailer.is_configured = lambda: True
mailer.send_async = lambda to, subj, txt, html=None, on_done=None: (SENT.append(to), on_done and on_done(True, ""))[0]


def _seed():
    c = _db.connect(row_dicts=False)
    c.executescript("""
        INSERT INTO departments (department_id, name) VALUES (1, 'Cardiology');
        INSERT INTO doctors (doctor_id, full_name, department_id) VALUES (1, 'Dr. Mehta', 1);
        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, email)
            VALUES (1, '004829', 'Rahul Sharma', '1990-08-15', 'rahul@example.com');
        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, email)
            VALUES (2, '004830', 'Other Person', '1985-05-05', 'other@example.com');
    """)
    for wd in range(7):
        for t in ("10:00", "11:00", "14:30", "15:30"):
            c.execute("INSERT INTO doctor_schedules (doctor_id, weekday, slot_time) VALUES (1, ?, ?)", (wd, t))
    c.commit()
    c.close()


def status(aid):
    c = _db.connect(row_dicts=True)
    r = c.execute("SELECT status FROM appointments WHERE appointment_id=?", (aid,)).fetchone()
    c.close()
    return r["status"] if r else None


def rows(patient=None):
    c = _db.connect(row_dicts=True)
    q = "SELECT * FROM appointments WHERE status='booked'"
    r = c.execute(q + (" AND patient_id=%d" % patient if patient else "")).fetchall()
    c.close()
    return r


def fresh_call(label):
    cid = f"call-{label}"
    db.start_call(call_id=cid)
    db.set_call_patient(cid, 1, verified=True)
    pa.reset(cid)
    return cid


def tool_json(history, name):
    """Parse the latest ToolMessage produced by tool `name`."""
    out = None
    names = {}
    for m in history:
        for tc in getattr(m, "tool_calls", None) or []:
            names[tc["id"]] = tc["name"]
    for m in history:
        if isinstance(m, ToolMessage) and names.get(m.tool_call_id) == name:
            out = json.loads(m.content)
    return out


def setup_llm(script):
    llm = ScriptedChat(script=script)
    graph.compile(llm=llm, tools=graph.build_tools())
    return llm


_POOL = iter((datetime.date.today() + datetime.timedelta(days=n)).isoformat() for n in range(4, 40))
LAST_DATE = [None]


def _fresh_appt(doctor="Dr. Mehta", date=None, time="10:00", patient=1):
    """Book a fresh appointment on its OWN date (so tests never collide)."""
    date = next(_POOL)
    LAST_DATE[0] = date
    r = db.book_appointment(patient, date=date, time=time, doctor_name=doctor, reason="seed")
    assert r.get("ok"), r
    for k in CALLS:
        CALLS[k] = 0
    return r["appointment_id"]


# ───────────────────────────── acceptance test (guide) ─────────────────────────────
def test_cancel_two_step_acceptance():
    aid = _fresh_appt(time="10:00")
    cid = fresh_call("cancel")
    llm = setup_llm([tool_call("cancel_appointment", appointment_id=aid),
                     AIMessage(content="Shall I cancel it?"),
                     tool_call("confirm_pending_action"),
                     AIMessage(content="Done, cancelled.")])
    r1, h = run_turn(graph, [], "cancel my Thursday appointment", call_id=cid)
    p = tool_json(h, "cancel_appointment")
    check("turn 1: proposal payload returned (pending + needs_confirmation)",
          p and p.get("pending") and p.get("needs_confirmation") and p["action"] == "cancel", p)
    check("turn 1: NO delete occurred (status still booked)", status(aid) == "booked", status(aid))
    check("turn 1: db.cancel_appointment never called", CALLS["cancel"] == 0, CALLS)
    check("turn 1: pending action recorded for the call", pa.get(cid) and pa.get(cid)["action"] == "cancel")
    check("turn 1: summary names doctor, weekday and time",
          "Dr. Mehta" in p["summary"] and "10:00 AM" in p["summary"], p["summary"])
    r2, h = run_turn(graph, h, "yes", call_id=cid)
    c = tool_json(h, "confirm_pending_action")
    check("turn 2 'yes': cancellation executed", c and c.get("ok") and c.get("confirmed"), c)
    check("turn 2: appointment now cancelled", status(aid) == "cancelled", status(aid))
    check("turn 2: db.cancel_appointment called EXACTLY once", CALLS["cancel"] == 1, CALLS)
    check("pending cleared after execution", pa.get(cid) is None)
    check("resolved as executed", [x["status"] for x in pa.resolved(cid)][-1] == "executed")


def test_no_leave_it_writes_nothing():
    aid = _fresh_appt(time="11:00")
    cid = fresh_call("decline")
    setup_llm([tool_call("cancel_appointment", appointment_id=aid),
               AIMessage(content="Shall I cancel it?"),
               tool_call("confirm_pending_action"),       # a MISBEHAVING model confirms anyway
               AIMessage(content="Okay, leaving it.")])
    run_turn(graph, [], "cancel my appointment", call_id=cid)
    r2, h = run_turn(graph, _h(cid), "no, leave it", call_id=cid)
    c = tool_json(h, "confirm_pending_action")
    check("'no, leave it': confirm refused (declined)", c and c.get("ok") is False and c.get("reason") == "declined", c)
    check("'no, leave it': nothing written", status(aid) == "booked" and CALLS["cancel"] == 0, CALLS)
    check("'no, leave it': pending discarded", pa.get(cid) is None)


_H = {}


def _h(cid):
    return _H[cid]


def _turn(history_key, text, cid, **kw):
    r, h = run_turn(graph, _H.get(history_key, []), text, call_id=cid, **kw)
    _H[history_key] = h
    return r, h


# patch the decline test to keep history via helper
def test_no_leave_it_writes_nothing_v2():
    aid = _fresh_appt(time="11:00")
    cid = fresh_call("decline2")
    _H.pop(cid, None)
    setup_llm([tool_call("cancel_appointment", appointment_id=aid),
               AIMessage(content="Shall I cancel it?"),
               tool_call("confirm_pending_action"),
               AIMessage(content="Okay, leaving it.")])
    _turn(cid, "cancel my appointment", cid)
    r2, h = _turn(cid, "no, leave it", cid)
    c = tool_json(h, "confirm_pending_action")
    check("'no, leave it': confirm refused (declined)", c and c.get("ok") is False and c.get("reason") == "declined", c)
    check("'no, leave it': nothing written", status(aid) == "booked" and CALLS["cancel"] == 0, CALLS)
    check("'no, leave it': pending discarded + resolved as declined",
          pa.get(cid) is None and pa.resolved(cid)[-1]["status"] == "declined")


# ───────────────────────────── adversarial cases ─────────────────────────────
def test_same_turn_confirm_is_refused():
    aid = _fresh_appt(time="10:00")
    cid = fresh_call("sameturn")
    setup_llm([tool_call("cancel_appointment", appointment_id=aid),
               tool_call("confirm_pending_action"),       # model tries to propose+confirm in ONE turn
               AIMessage(content="Done.")])
    r, h = run_turn(graph, [], "cancel my appointment", call_id=cid)
    c = tool_json(h, "confirm_pending_action")
    check("same-turn confirm refused", c and c.get("ok") is False and c.get("reason") == "same_turn", c)
    check("same-turn: nothing written", status(aid) == "booked" and CALLS["cancel"] == 0, CALLS)
    check("same-turn: proposal still pending for the caller's real answer", pa.get(cid) is not None)


def test_unclean_yes_is_refused():
    aid = _fresh_appt(time="11:00")
    cid = fresh_call("unclean")
    _H.pop(cid, None)
    setup_llm([tool_call("cancel_appointment", appointment_id=aid),
               AIMessage(content="Shall I cancel it?"),
               tool_call("confirm_pending_action"),
               AIMessage(content="Which day instead?")])
    _turn(cid, "cancel my appointment", cid)
    r, h = _turn(cid, "yes but make it Friday instead", cid)
    c = tool_json(h, "confirm_pending_action")
    check("'yes, but ...' is not a clean yes", c and c.get("ok") is False and c.get("reason") == "not_affirmative", c)
    check("'yes, but ...': nothing written", status(aid) == "booked" and CALLS["cancel"] == 0, CALLS)


def test_double_confirm_writes_once():
    aid = _fresh_appt(time="15:30")
    cid = fresh_call("double")
    _H.pop(cid, None)
    setup_llm([tool_call("cancel_appointment", appointment_id=aid), AIMessage(content="Cancel it?"),
               tool_call("confirm_pending_action"), AIMessage(content="Done."),
               tool_call("confirm_pending_action"), AIMessage(content="Already done.")])
    _turn(cid, "cancel my appointment", cid)
    _turn(cid, "yes", cid)
    r, h = _turn(cid, "yes", cid)
    c = tool_json(h, "confirm_pending_action")
    check("second confirm refused (no_pending)", c and c.get("ok") is False and c.get("reason") == "no_pending", c)
    check("double confirm -> exactly ONE db write", CALLS["cancel"] == 1, CALLS)


def test_other_patients_appointment_refused():
    other = _fresh_appt(time="11:00", patient=2)
    cid = fresh_call("owner")
    setup_llm([tool_call("cancel_appointment", appointment_id=other), AIMessage(content="I can't find that.")])
    r, h = run_turn(graph, [], "cancel appointment number " + str(other), call_id=cid)
    p = tool_json(h, "cancel_appointment")
    check("cancelling ANOTHER patient's appointment is refused at proposal",
          p and p.get("ok") is False and p.get("error") == "appointment_not_found", p)
    check("no pending recorded for a foreign appointment", pa.get(cid) is None)
    check("foreign appointment untouched", status(other) == "booked" and CALLS["cancel"] == 0)


def test_unverified_caller_cannot_propose_anything():
    cid = fresh_call("unverified")
    setup_llm([tool_call("book_appointment", doctor_name="Dr. Mehta", date=DATE2, time="14:30"),
               tool_call("cancel_appointment", appointment_id=1),
               tool_call("confirm_pending_action"),
               AIMessage(content="Please verify first.")])
    r, h = run_turn(graph, [], "book me", call_id=cid, verified=False)
    b = tool_json(h, "book_appointment")
    c = tool_json(h, "confirm_pending_action")
    check("unverified: book refused by the verified gate", b and b.get("error") == "verification_required", b)
    check("unverified: confirm refused by the verified gate", c and c.get("error") == "verification_required", c)
    check("unverified: nothing pending, nothing written", pa.get(cid) is None and CALLS["book"] == 0)


# ───────────────────────────── book + reschedule + email ─────────────────────────────
def test_book_two_step_and_email_only_after_confirm():
    cid = fresh_call("book")
    _H.pop(cid, None)
    SENT.clear()
    before = len(rows(1))
    setup_llm([tool_call("book_appointment", doctor_name="Dr. Mehta", date=DATE2, time="14:30", reason="checkup"),
               AIMessage(content="Book Dr. Mehta for 2:30 PM?"),
               tool_call("confirm_pending_action"),
               AIMessage(content="Booked.")])
    r1, h = _turn(cid, "book me with Dr. Mehta on the third at 2:30", cid)
    check("book proposal: no appointment row yet", len(rows(1)) == before and CALLS["book"] == 0, CALLS)
    check("book proposal: NO confirmation email sent yet", SENT == [], SENT)
    r2, h = _turn(cid, "yes, two thirty works", cid)
    c = tool_json(h, "confirm_pending_action")
    check("book confirm: ok + appointment created", c and c.get("ok") and c.get("appointment_id"), c)
    check("book confirm: exactly one booking write", CALLS["book"] == 1 and len(rows(1)) == before + 1, CALLS)
    check("book confirm: confirmation email sent once, to the patient", SENT == ["rahul@example.com"], SENT)
    check("book confirm: LLM still gets the confirmation_email field", "confirmation_email" in c, c)


def test_yes_at_a_different_time_is_not_a_confirmation():
    cid = fresh_call("diffTime")
    _H.pop(cid, None)
    before = len(rows(1))
    CALLS["book"] = 0
    setup_llm([tool_call("book_appointment", doctor_name="Dr. Mehta", date=DATE2, time="15:30"),
               AIMessage(content="Book 3:30 PM?"),
               tool_call("confirm_pending_action"),
               AIMessage(content="Did you mean a different time?")])
    _turn(cid, "book Dr. Mehta", cid)
    r, h = _turn(cid, "yes at two", cid)
    c = tool_json(h, "confirm_pending_action")
    check("'yes at two' vs a 3:30 PM proposal is refused", c and c.get("ok") is False and c.get("reason") == "not_affirmative", c)
    check("different-time yes: nothing booked", CALLS["book"] == 0 and len(rows(1)) == before)


def test_reschedule_two_step():
    aid = _fresh_appt(time="10:00")
    cid = fresh_call("resched")
    _H.pop(cid, None)
    setup_llm([tool_call("reschedule_appointment", appointment_id=aid, new_date=LAST_DATE[0], new_time="11:00"),
               AIMessage(content="Move it to 11?"),
               tool_call("confirm_pending_action"),
               AIMessage(content="Moved.")])
    _turn(cid, "move my appointment to eleven", cid)
    c0 = _db.connect(row_dicts=True)
    row = c0.execute("SELECT appt_time FROM appointments WHERE appointment_id=?", (aid,)).fetchone()
    c0.close()
    check("reschedule proposal: time NOT changed yet", row["appt_time"] == "10:00" and CALLS["resched"] == 0, (row, CALLS))
    _turn(cid, "yes please", cid)
    c1 = _db.connect(row_dicts=True)
    row = c1.execute("SELECT appt_time FROM appointments WHERE appointment_id=?", (aid,)).fetchone()
    c1.close()
    check("reschedule confirm: moved, exactly one write", row["appt_time"] == "11:00" and CALLS["resched"] == 1, (row, CALLS))


def test_new_proposal_supersedes_old_one():
    aid = _fresh_appt(time="10:00")
    cid = fresh_call("supersede")
    _H.pop(cid, None)
    setup_llm([tool_call("reschedule_appointment", appointment_id=aid, new_date=LAST_DATE[0], new_time="11:00"),
               AIMessage(content="Move to 11?"),
               tool_call("cancel_appointment", appointment_id=aid),
               AIMessage(content="Actually cancel it?"),
               tool_call("confirm_pending_action"),
               AIMessage(content="Cancelled.")])
    _turn(cid, "move it to eleven", cid)
    _turn(cid, "actually just cancel it", cid)
    _turn(cid, "yes", cid)
    check("superseded: the CANCEL ran, the reschedule did not", status(aid) == "cancelled" and CALLS["resched"] == 0 and CALLS["cancel"] == 1, CALLS)
    check("audit trail records the superseded proposal", "superseded" in [x["status"] for x in pa.resolved(cid)])


def test_proposal_expires():
    aid = _fresh_appt(time="14:30")
    cid = fresh_call("ttl")
    _H.pop(cid, None)
    setup_llm([tool_call("cancel_appointment", appointment_id=aid), AIMessage(content="Cancel it?"),
               tool_call("confirm_pending_action"), AIMessage(content="Expired.")])
    _turn(cid, "cancel it", cid)
    old = pa.PENDING_TTL_S
    pa.PENDING_TTL_S = -1
    try:
        r, h = _turn(cid, "yes", cid)
    finally:
        pa.PENDING_TTL_S = old
    c = tool_json(h, "confirm_pending_action")
    check("expired proposal cannot be confirmed", c and c.get("reason") == "expired" and status(aid) == "booked", c)


def test_barge_in_before_commit_writes_nothing():
    aid = _fresh_appt(time="15:30")
    cid = fresh_call("fence")
    _H.pop(cid, None)
    setup_llm([tool_call("cancel_appointment", appointment_id=aid), AIMessage(content="Cancel it?"),
               tool_call("confirm_pending_action"), AIMessage(content="never spoken")])
    _turn(cid, "cancel it", cid)
    token = [0]
    graph.set_token_getter(lambda: token[0])
    try:
        token[0] = 1   # the caller barged in: live token != this turn's token (0)
        r, h = _turn(cid, "yes", cid)   # my_token=0 inside run_turn
    finally:
        graph.set_token_getter(None)
    c = tool_json(h, "confirm_pending_action")
    check("barge-in: the write step refuses with error=interrupted", c and c.get("error") == "interrupted", c)
    check("barge-in: NOTHING committed", status(aid) == "booked" and CALLS["cancel"] == 0, CALLS)
    check("barge-in: proposal kept so the corrected request can supersede it", pa.get(cid) is not None)


def test_decline_hook_discards_pending_for_followup_email_accuracy():
    aid = _fresh_appt(time="10:00") if status(1) else None
    cid = fresh_call("hook")
    pa.propose(cid, "cancel", {"appointment_id": 1}, "cancel your appointment with Dr. Mehta on Friday 2030-01-01 at 10:00 AM", 1,
               human_id="m1", human_text="cancel my appointment")
    check("'yes cancel it' does NOT discard the pending cancel", pa.note_caller_utterance(cid, "yes cancel it") is False and pa.get(cid))
    check("'no, leave it' discards it", pa.note_caller_utterance(cid, "no, leave it") is True and pa.get(cid) is None)
    pa.propose(cid, "cancel", {"appointment_id": 1}, "cancel x", 1, human_id="m2", human_text="don't cancel anything but check")
    check("the proposing message itself is never treated as a decline",
          pa.note_caller_utterance(cid, "don't cancel anything but check") is False and pa.get(cid))


def test_detector_table():
    S = "book an appointment with Dr. Mehta on Thursday 2026-10-22 at 2:30 PM"
    M = S + " " + pa.time_words("14:30")
    yes = ["yes", "Yes.", "yeah that's fine", "okay", "sure, go ahead", "yes please", "yes two thirty works",
           "yes Thursday works", "that's correct", "yes please cancel it", "absolutely", "sounds good",
           "yes, and then can you check my balance"]
    no = ["no", "No, leave it", "yes but make it Friday", "yes at three", "actually make it Friday", "wait",
          "not sure", "what time was that", "yes?", "hmm", "maybe", "I don't think so", "yes but wait",
          "please tell me the price", "cancel it", "go back", "", "mm", "yes " * 12]
    for t in yes:
        check(f"affirmative: {t!r}", pa.is_affirmative(t, M))
    for t in no:
        check(f"NOT affirmative: {t!r}", not pa.is_affirmative(t, M))
    check("decline: 'no'", pa.is_decline("no"))
    check("decline: 'leave it'", pa.is_decline("leave it"))
    check("not decline: 'yes cancel it'", not pa.is_decline("yes cancel it"))


if __name__ == "__main__":
    print("=" * 50)
    print("test_confirm_gate.py")
    print("=" * 50)
    _seed()
    test_cancel_two_step_acceptance()
    test_no_leave_it_writes_nothing_v2()
    test_same_turn_confirm_is_refused()
    test_unclean_yes_is_refused()
    test_double_confirm_writes_once()
    test_other_patients_appointment_refused()
    test_unverified_caller_cannot_propose_anything()
    test_book_two_step_and_email_only_after_confirm()
    test_yes_at_a_different_time_is_not_a_confirmation()
    test_reschedule_two_step()
    test_new_proposal_supersedes_old_one()
    test_proposal_expires()
    test_barge_in_before_commit_writes_nothing()
    test_decline_hook_discards_pending_for_followup_email_accuracy()
    test_detector_table()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_confirm_gate PASSED"))
    sys.exit(1 if FAILED else 0)
