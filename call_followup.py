"""Dropped / interrupted-call follow-up email (Feature 9).

When a call ends abnormally, or ends with a booking/cancel/reschedule the caller
was asked to confirm but never did, a VERIFIED caller with an email on file gets
one email saying where we left off. If a confirmation email failed to send during
the call, it is retried once.

Rules (feature guide invariant 12 + section 9):
  * sent through mailer.send_async (daemon thread) - never blocks the call, and a
    failure or missing configuration is silent;
  * only for VERIFIED callers (an email address is never trusted before identity);
  * NOT on a clean goodbye with nothing pending;
  * at most one "incomplete" email per call, even though several call-end paths
    (LLM failure, max duration, goodbye, shutdown) can all reach here.

The body is deliberately OPERATIONAL ("you were about to book Dr. X - not
confirmed"). The LLM's free-text call summary is not emailed: it can contain
clinical detail and email is not a confidential channel.
"""
import threading

import pending_actions

# End reasons where the SYSTEM cut the call (the caller did not choose to leave).
SYSTEM_CUT_REASONS = {"error_incomplete", "max_duration_reached"}

_LOCK = threading.Lock()
_HANDLES = {}          # call_id -> Handle (also the once-per-call guard)

GENERIC_LINE = "Our call ended before we could finish helping you."


class Handle:
    """Lets the shutdown path wait a BOUNDED time for the mail thread."""

    def __init__(self):
        self._done = threading.Event()
        self.sent_incomplete = False
        self.retried = 0
        self.skipped_reason = ""

    def wait(self, timeout=3.0):
        return self._done.wait(timeout)


def decide(end_reason, pending, failures):
    """(send_incomplete, confirmations_to_retry)."""
    send = bool(pending) or (end_reason in SYSTEM_CUT_REASONS)
    return send, list(failures or [])


def reset():
    with _LOCK:
        _HANDLES.clear()


def start(call_id, patient_id, end_reason, *, db_mod=None, mailer_mod=None, resend=None):
    """Decide + send on a daemon thread. Returns a Handle (the SAME one if this call
    already went through here). The pending-action / failure snapshot is taken
    synchronously, before any thread starts."""
    with _LOCK:
        if call_id in _HANDLES:
            return _HANDLES[call_id]
        h = Handle()
        _HANDLES[call_id] = h

    pending = pending_actions.get(call_id)
    failures = pending_actions.confirmation_failures(call_id)
    send_incomplete, retry = decide(end_reason, pending, failures)

    if not patient_id:
        h.skipped_reason = "caller not verified"
        h._done.set()
        return h
    if not send_incomplete and not retry:
        h.skipped_reason = "nothing pending and a clean end"
        h._done.set()
        return h

    def _run():
        try:
            import db as _db
            import mailer as _mailer
            dbm = db_mod or _db
            mm = mailer_mod or _mailer
            res = dbm.get_patient_summary(int(patient_id)) or {}
            patient = res.get("patient") if res.get("ok") and res.get("found") else None
            email = ((patient or {}).get("email") or "").strip()
            if not patient or "@" not in email:
                h.skipped_reason = "no email on file"
                return
            name = patient.get("full_name", "")

            if retry:
                rs = resend
                if rs is None:
                    import graph as _graph
                    rs = _graph._send_confirmation
                for f in retry:
                    try:
                        rs(f["appt"], f.get("reason", ""), call_id)
                        h.retried += 1
                    except Exception as exc:  # never let a retry break shutdown
                        print(f"  [FOLLOWUP] confirmation retry skipped: {exc}")

            if send_incomplete:
                pend = None
                if pending:
                    pend = {"summary": pending.get("summary", ""),
                            "action": pending.get("action", "")}
                subject, text, html = mm.incomplete_call_notice(
                    name, GENERIC_LINE, pending_action=pend)
                h.sent_incomplete = True
                done = threading.Event()
                mm.send_async(email, subject, text, html,
                              on_done=lambda ok, err: done.set())
                # bounded wait so wait() reflects the real send, never longer than 10s
                done.wait(10)
        except Exception as exc:  # follow-up must never break a call
            print(f"  [FOLLOWUP] skipped: {exc}")
        finally:
            h._done.set()

    threading.Thread(target=_run, name="call-followup", daemon=True).start()
    return h
