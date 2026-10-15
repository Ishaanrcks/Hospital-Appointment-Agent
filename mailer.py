"""Outbound email via Gmail SMTP (stdlib only).

Sends on a background daemon thread so it NEVER blocks the voice path. No-ops
cleanly when MAIL_ENABLED is not 'true' or the SMTP settings are missing — the
agent keeps working, it just doesn't send.

Environment:
  MAIL_ENABLED     'true' to actually send (default 'false')
  MAIL_FROM        the From address — must equal SMTP_USER for Gmail
  MAIL_FROM_NAME   display name (default 'City Hospital Appointments')
  SMTP_HOST        default 'smtp.gmail.com'
  SMTP_PORT        587 (STARTTLS) or 465 (SSL); default 587
  SMTP_USER        full Gmail address
  SMTP_PASSWORD    Google App Password (16 chars, NOT the account password)
"""
import datetime
import os
import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import formataddr

_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _cfg():
    user = os.environ.get("SMTP_USER", "").strip()
    return {
        "enabled": os.environ.get("MAIL_ENABLED", "false").strip().lower() == "true",
        "host": os.environ.get("SMTP_HOST", "smtp.gmail.com").strip(),
        "port": int(os.environ.get("SMTP_PORT", "587") or 587),
        "user": user,
        "password": os.environ.get("SMTP_PASSWORD", "").replace(" ", ""),
        "from_addr": (os.environ.get("MAIL_FROM", "").strip() or user),
        "from_name": os.environ.get("MAIL_FROM_NAME", "City Hospital Appointments").strip(),
    }


def is_configured():
    c = _cfg()
    return bool(c["enabled"] and c["user"] and c["password"] and c["from_addr"])


def status():
    """Human-readable one-liner for a startup log line."""
    c = _cfg()
    if not c["enabled"]:
        return "email disabled (set MAIL_ENABLED=true to send confirmations)"
    for key in ("user", "password", "from_addr"):
        if not c[key]:
            return f"email misconfigured (missing SMTP_{key.upper().replace('FROM_ADDR', 'USER')})"
    return f"email ready via {c['host']}:{c['port']} as {c['from_addr']}"


def _send_sync(to_addr, subject, text_body, html_body=None):
    c = _cfg()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((c["from_name"], c["from_addr"]))
    msg["To"] = to_addr
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()
    if c["port"] == 465:
        with smtplib.SMTP_SSL(c["host"], c["port"], context=context, timeout=20) as s:
            s.login(c["user"], c["password"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(c["host"], c["port"], timeout=20) as s:
            s.ehlo()
            s.starttls(context=context)
            s.login(c["user"], c["password"])
            s.send_message(msg)


def send_async(to_addr, subject, text_body, html_body=None, on_done=None):
    """Queue an email and return immediately. on_done(ok: bool, err: str) is
    called from the sender thread when finished (optional)."""
    to_addr = (to_addr or "").strip()
    if not is_configured():
        print(f"  [MAIL] not sent (disabled/unconfigured): {subject!r}")
        if on_done:
            on_done(False, "mail not configured")
        return
    if "@" not in to_addr or "." not in to_addr.split("@")[-1]:
        print(f"  [MAIL] not sent (no valid recipient): {to_addr!r}")
        if on_done:
            on_done(False, "no valid recipient")
        return

    def _run():
        try:
            _send_sync(to_addr, subject, text_body, html_body)
            print(f"  [MAIL] sent -> {to_addr}: {subject!r}")
            if on_done:
                on_done(True, "")
        except Exception as exc:  # noqa: BLE001
            print(f"  [MAIL] FAILED -> {to_addr}: {exc}")
            if on_done:
                on_done(False, str(exc))

    threading.Thread(target=_run, name="mailer", daemon=True).start()


# ── Appointment-confirmation template ──────────────────────────────────────
def _spoken_time(hhmm):
    try:
        h, m = (int(x) for x in hhmm.split(":"))
    except (ValueError, AttributeError):
        return hhmm
    ap = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {ap}"


def appointment_confirmation(*, patient_name, doctor_name, department, slot_date,
                             slot_time, weekday, appointment_id,
                             hospital_name="City Hospital", reason=""):
    """Return (subject, text_body, html_body) for a booking confirmation."""
    first = (patient_name or "there").split()[0] if patient_name else "there"
    dept = f" ({department})" if department else ""
    if not weekday:
        try:
            weekday = _DAYS[datetime.date.fromisoformat(slot_date).weekday()]
        except (ValueError, TypeError):
            weekday = ""
    when = f"{weekday + ', ' if weekday else ''}{slot_date} at {_spoken_time(slot_time)}"
    ref = f"APT-{int(appointment_id):05d}"
    reason_line = f"\n  Reason:      {reason}" if reason else ""

    subject = f"Appointment confirmed — {doctor_name}, {weekday} at {_spoken_time(slot_time)}"

    text_body = (
        f"Hi {first},\n\n"
        f"Your appointment at {hospital_name} is confirmed.\n\n"
        f"  Doctor:      {doctor_name}{dept}\n"
        f"  When:        {when}{reason_line}\n"
        f"  Reference:   {ref}\n\n"
        f"Please arrive 10 minutes early and bring a photo ID and your insurance "
        f"card. To change or cancel, call us back and quote your reference number.\n\n"
        f"{hospital_name}\n"
        f"This is an automated message — please do not reply.\n"
    )

    html_body = f"""\
<html><body style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;
color:#1a1a1a;line-height:1.5;max-width:520px;margin:0 auto">
  <h2 style="margin:0 0 4px">Appointment confirmed</h2>
  <p style="color:#555;margin:0 0 16px">{hospital_name}</p>
  <p>Hi {first}, your appointment is booked:</p>
  <table style="border-collapse:collapse;margin:12px 0">
    <tr><td style="padding:4px 16px 4px 0;color:#666">Doctor</td>
        <td style="padding:4px 0"><strong>{doctor_name}</strong>{dept}</td></tr>
    <tr><td style="padding:4px 16px 4px 0;color:#666">When</td>
        <td style="padding:4px 0"><strong>{when}</strong></td></tr>
    {"<tr><td style='padding:4px 16px 4px 0;color:#666'>Reason</td><td style='padding:4px 0'>" + reason + "</td></tr>" if reason else ""}
    <tr><td style="padding:4px 16px 4px 0;color:#666">Reference</td>
        <td style="padding:4px 0">{ref}</td></tr>
  </table>
  <p style="color:#555;font-size:14px">Please arrive 10 minutes early with a
  photo ID and your insurance card. To change or cancel, call us back and quote
  your reference number.</p>
  <p style="color:#999;font-size:12px">This is an automated message — please do not reply.</p>
</body></html>
"""
    return subject, text_body, html_body



# ── Dropped / interrupted-call follow-up template (Feature 9) ──────────────
def incomplete_call_notice(patient_name, summary, pending_action=None,
                           hospital_name="City Hospital"):
    """Return (subject, text_body, html_body) for a "we got disconnected" email.

    `summary` is a short OPERATIONAL line ("Our call ended before we finished").
    `pending_action`, when given, is {"summary": "...", "action": "book|cancel|reschedule"}
    for a change the caller had been asked to confirm but never did - the email says
    plainly that it was NOT completed, so nobody believes a cancellation went through.
    Everything interpolated into the HTML is escaped (names / summaries come from
    callers and an LLM)."""
    import html as _html
    first = (patient_name or "there").split()[0] if patient_name else "there"
    lines = [(summary or "Our call ended before we could finish helping you.").strip()]
    not_done = ""
    if pending_action and pending_action.get("summary"):
        lines.append(f"Where we left off: you were about to {pending_action['summary']}.")
        not_done = ("This change was NOT completed. Your existing appointments are "
                    "unchanged until you confirm.")
    subject = "We got disconnected \u2014 here's where we left off"
    text_body = (
        f"Hi {first},\n\n"
        + "\n".join(lines) + "\n\n"
        + (not_done + "\n\n" if not_done else "")
        + f"Please call {hospital_name} back to finish. We're sorry for the interruption.\n\n"
        f"{hospital_name}\n"
        "This is an automated message \u2014 please do not reply.\n"
    )
    e = _html.escape
    html_lines = "".join(f"<p>{e(x)}</p>" for x in lines)
    html_body = f"""\
<html><body style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;
color:#1a1a1a;line-height:1.5;max-width:520px;margin:0 auto">
  <h2 style="margin:0 0 4px">We got disconnected</h2>
  <p style="color:#555;margin:0 0 16px">{e(hospital_name)}</p>
  <p>Hi {e(first)},</p>
  {html_lines}
  {"<p><strong>" + e(not_done) + "</strong></p>" if not_done else ""}
  <p>Please call us back to finish. We're sorry for the interruption.</p>
  <p style="color:#999;font-size:12px">This is an automated message \u2014 please do not reply.</p>
</body></html>
"""
    return subject, text_body, html_body


if __name__ == "__main__":
    print(status())
    subj, txt, _ = appointment_confirmation(
        patient_name="Rahul Sharma", doctor_name="Dr. Rao", department="Orthopaedics",
        slot_date="2026-09-15", slot_time="11:00", weekday="Monday", appointment_id=42,
        reason="knee pain")
    print("\n" + subj + "\n\n" + txt)
