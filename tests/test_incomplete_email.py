"""test_incomplete_email.py - Feature 9: interrupted / dropped-call follow-up email.

Acceptance: a call ending with an UNCONFIRMED pending booking for a verified
patient with an email -> mailer.send_async called ONCE with the incomplete-call
template; a clean goodbye with nothing pending -> NO email.
"""
import os
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED  # noqa: E402

_tmp = make_temp_db()
import _db  # noqa: E402
import call_followup as cf  # noqa: E402
import mailer  # noqa: E402
import pending_actions as pa  # noqa: E402

SENT = []


def fake_send(to, subject, text, html=None, on_done=None):
    SENT.append({"to": to, "subject": subject, "text": text, "html": html})
    if on_done:
        on_done(True, "")


FAKE_MAILER = types.SimpleNamespace(send_async=fake_send,
                                    incomplete_call_notice=mailer.incomplete_call_notice)


def _seed():
    c = _db.connect(row_dicts=False)
    c.executescript("""
        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, email)
            VALUES (1, '1', 'Rahul Sharma', '1990-08-15', 'rahul@example.com');
        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth)
            VALUES (2, '2', 'No Email', '1980-01-01');
    """)
    c.commit(); c.close()


def go(call, patient, reason, pending=True, summary="book an appointment with Dr. Mehta on Thursday 2026-10-22 at 2:30 PM"):
    cf.reset(); pa.reset(call); SENT.clear()
    if pending:
        pa.propose(call, "book", {}, summary, patient or 1, human_id="m1", human_text="book")
    h = cf.start(call, patient, reason, mailer_mod=FAKE_MAILER)
    h.wait(3)
    return h


def test_acceptance_pending_booking_sends_one_email():
    h = go("a1", 1, "agent_shutdown")
    check("exactly ONE email sent", len(SENT) == 1, SENT)
    m = SENT[0]
    check("sent to the patient's address on file", m["to"] == "rahul@example.com")
    check("uses the incomplete-call template (subject)", "disconnected" in m["subject"].lower(), m["subject"])
    check("says where we left off (the pending booking)", "Dr. Mehta" in m["text"] and "2:30 PM" in m["text"], m["text"])
    check("says plainly it was NOT completed", "NOT completed" in m["text"], m["text"])
    check("does not promise replies are read", "do not reply" in m["text"])


def test_clean_goodbye_nothing_pending_sends_nothing():
    h = go("a2", 1, "caller_ended", pending=False)
    check("clean goodbye + nothing pending -> NO email", SENT == [] and h.skipped_reason, (SENT, h.skipped_reason))


def test_clean_goodbye_with_unconfirmed_action_still_emails():
    go("a3", 1, "caller_ended")
    check("unconfirmed pending action on a clean goodbye -> email", len(SENT) == 1, SENT)


def test_system_cut_without_pending_sends_generic_notice():
    for reason in ("error_incomplete", "max_duration_reached"):
        go("a4" + reason, 1, reason, pending=False)
        check(f"{reason}: generic notice sent (exactly one)", len(SENT) == 1 and cf.GENERIC_LINE in SENT[0]["text"], SENT)
        check(f"{reason}: no invented 'where we left off'", "Where we left off" not in SENT[0]["text"], SENT[0]["text"])


def test_hangup_or_ctrl_c_without_pending_sends_nothing():
    go("a5", 1, "agent_shutdown", pending=False)
    check("shutdown with nothing pending -> no email (no dev-run spam)", SENT == [])


def test_unverified_never_emailed():
    h = go("a6", None, "error_incomplete")
    check("unverified caller -> never emailed", SENT == [] and h.skipped_reason == "caller not verified", h.skipped_reason)


def test_verified_but_no_email_on_file():
    h = go("a7", 2, "error_incomplete")
    check("no email on file -> silent no-op", SENT == [] and h.skipped_reason == "no email on file", h.skipped_reason)


def test_once_per_call_even_if_several_end_paths_fire():
    cf.reset(); pa.reset("a8"); SENT.clear()
    pa.propose("a8", "cancel", {}, "cancel your appointment", 1, human_id="x", human_text="cancel")
    h1 = cf.start("a8", 1, "error_incomplete", mailer_mod=FAKE_MAILER); h1.wait(3)
    h2 = cf.start("a8", 1, "agent_shutdown", mailer_mod=FAKE_MAILER); h2.wait(3)
    check("second end-path returns the same handle, no 2nd email", h1 is h2 and len(SENT) == 1, SENT)


def test_no_email_after_the_action_was_executed_or_declined():
    for outcome in ("executed", "declined"):
        cf.reset(); pa.reset("a9" + outcome); SENT.clear()
        pa.propose("a9" + outcome, "book", {}, "book x", 1, human_id="x", human_text="book")
        pa.resolve("a9" + outcome, outcome)
        h = cf.start("a9" + outcome, 1, "caller_ended", mailer_mod=FAKE_MAILER); h.wait(3)
        check(f"pending {outcome} -> no 'incomplete' email", SENT == [], SENT)


def test_failed_confirmation_is_retried_once_and_not_emailed_as_incomplete():
    cf.reset(); pa.reset("b1"); SENT.clear()
    appt = {"appointment_id": 5, "patient_email": "rahul@example.com", "doctor_name": "Dr. Mehta"}
    pa.note_confirmation_failure("b1", appt, "checkup", "smtp timeout")
    resent = []
    h = cf.start("b1", 1, "caller_ended", mailer_mod=FAKE_MAILER,
                 resend=lambda a, r, c: resent.append((a["appointment_id"], r, c)))
    h.wait(3)
    check("failed confirmation retried exactly once", resent == [(5, "checkup", "b1")], resent)
    check("a clean end with only a retry sends NO incomplete notice", SENT == [])


def test_html_is_escaped():
    go("b2", 1, "agent_shutdown", summary="cancel <script>alert(1)</script> & co")
    check("script tag escaped in the HTML part", "<script>" not in SENT[0]["html"] and "&lt;script&gt;" in SENT[0]["html"], SENT[0]["html"][:400])


def test_never_blocks_the_caller():
    class SlowDb:
        @staticmethod
        def get_patient_summary(pid):
            time.sleep(1.0)
            return {"ok": True, "found": True, "patient": {"email": "rahul@example.com", "full_name": "R S"}}
    cf.reset(); pa.reset("b3"); SENT.clear()
    pa.propose("b3", "book", {}, "book x", 1, human_id="x", human_text="b")
    t0 = time.time()
    h = cf.start("b3", 1, "agent_shutdown", db_mod=SlowDb, mailer_mod=FAKE_MAILER)
    dt = time.time() - t0
    check(f"start() returns immediately ({dt*1000:.0f} ms) even with a 1s slow lookup", dt < 0.3, dt)
    h.wait(4)
    check("...and the email still goes out afterwards", len(SENT) == 1)


def test_mail_unconfigured_is_a_silent_noop_with_real_mailer():
    os.environ.pop("MAIL_ENABLED", None)
    cf.reset(); pa.reset("b4")
    pa.propose("b4", "book", {}, "book x", 1, human_id="x", human_text="b")
    h = cf.start("b4", 1, "agent_shutdown")      # REAL mailer.send_async, unconfigured
    check("unconfigured mail never raises or hangs", h.wait(4) is True)


if __name__ == "__main__":
    print("=" * 50); print("test_incomplete_email.py"); print("=" * 50)
    _seed()
    test_acceptance_pending_booking_sends_one_email()
    test_clean_goodbye_nothing_pending_sends_nothing()
    test_clean_goodbye_with_unconfirmed_action_still_emails()
    test_system_cut_without_pending_sends_generic_notice()
    test_hangup_or_ctrl_c_without_pending_sends_nothing()
    test_unverified_never_emailed()
    test_verified_but_no_email_on_file()
    test_once_per_call_even_if_several_end_paths_fire()
    test_no_email_after_the_action_was_executed_or_declined()
    test_failed_confirmation_is_retried_once_and_not_emailed_as_incomplete()
    test_html_is_escaped()
    test_never_blocks_the_caller()
    test_mail_unconfigured_is_a_silent_noop_with_real_mailer()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_incomplete_email PASSED"))
    sys.exit(1 if FAILED else 0)
