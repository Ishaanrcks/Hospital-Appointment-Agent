"""Data-access layer for the City Hospital voice agent.

This is the ONLY module that runs SQL. Everything above it (the mock_db shim,
the call-logging in agent.py, and later the LangChain/LangGraph agent) calls
these functions and never touches sqlite3 directly.

Contract for every public function (so each can be a LangGraph tool as-is):
  * inputs are plain str / int / bool;
  * the return value is always a dict — {"ok": True, ...} or
    {"ok": False, "error": "...", "where": "<fn>"} — never a sqlite3.Row and
    never a raised exception reaching the caller;
  * the first line of the docstring is written to be the tool description.

Threading model
---------------
Reads open a short-lived connection and close it (WAL allows many concurrent
readers). Writes are handed to ONE background writer thread that owns ONE
connection:
  * logging calls (log_turn / log_tool_call / log_emergency_case) are
    fire-and-forget — they enqueue a job and return in microseconds, adding
    zero latency to the speech path;
  * result-bearing writes (start_call, book_slot, cancel_appointment, ...)
    enqueue a job and block on an Event until the writer returns the real
    result. They are all off the hot path.
No sqlite3 connection is ever shared between threads, so "SQLite objects
created in a thread ..." and "database is locked" cannot occur.

Call db.shutdown() on process exit to flush the queue (agent.py wires this
into the Ctrl+C handler in Phase 4).
"""
import datetime
import functools
import json
import os
import queue
import re
import sqlite3
import sys
import threading
import uuid

import _db
import hospital_config

_WRITE_TIMEOUT_S = 5.0


# ===========================================================================
#  small helpers
# ===========================================================================

def _now():
    """UTC 'YYYY-MM-DD HH:MM:SS' — matches SQLite CURRENT_TIMESTAMP."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_pid(value):
    """A patient_id is valid only if it is a positive integer."""
    n = _as_int(value)
    return n if (n is not None and n > 0) else None


def _need_pid(where):
    return {"ok": False,
            "error": "a valid patient_id (a verified patient) is required",
            "where": where}


def _not_owner(appointment_id, where):
    """Defense-in-depth refusal when an appointment does not belong to the
    verified caller. Mirrors the proposal-layer ownership check so these db
    writes can never act on another patient's record even if called directly."""
    return {"ok": False, "error": "not_owner",
            "appointment_id": appointment_id, "where": where}


def _norm_phone(value):
    if not value:
        return ""
    return re.sub(r"[^\d+]", "", str(value))


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE_RE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_spoken_email(raw):
    """Turn a dictated email into a real one: 'sam at the rate gmail dot com'
    -> 'sam@gmail.com'. Handles the common spoken separators."""
    s = (raw or "").strip().lower()
    if not s:
        return ""
    s = re.sub(r"\s*\bat\s+the\s+rate\s+(?:of\s+)?", "@", s)
    s = re.sub(r"\s*\bat\s*rate\b\s*", "@", s)
    if "@" not in s:
        s = re.sub(r"\s+\bat\b\s+", "@", s, count=1)
    s = re.sub(r"\s*\bdot\b\s*", ".", s)
    s = re.sub(r"\s*\b(?:underscore|under score)\b\s*", "_", s)
    s = re.sub(r"\s*\b(?:dash|hyphen|minus)\b\s*", "-", s)
    s = re.sub(r"\s*\bplus\b\s*", "+", s)
    s = s.replace(" ", "")
    s = re.sub(r"@{2,}", "@", s)
    s = re.sub(r"\.{2,}", ".", s).strip(".")
    return s


def _norm_date(value):
    """Accept 'YYYY-MM-DD' as-is; tolerate 'DD/MM/YYYY' / 'DD-MM-YYYY'."""
    if not value:
        return ""
    s = str(value).strip()
    if _ISO_DATE_RE.match(s):
        return s
    m = _DMY_DATE_RE.match(s)
    if m:
        d, mo, y = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d}"
    return s


def _fmt_allergy(row):
    substance = row["substance"]
    severity = row.get("severity")
    return f"{substance} ({severity})" if severity else substance


def _short_date(ts):
    return (ts or "")[:10]


def _require_db():
    path = _db.get_db_path()
    if not os.path.exists(path):
        raise RuntimeError(
            f"database not initialised at {path} — run: python init_db.py")


def _safe(fn):
    """Wrap a public function so it can never raise into the caller."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - deliberate catch-all
            return {"ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "where": fn.__name__}
    return wrapper


class _ReadConn:
    """Context manager: a fresh read connection, always closed."""

    def __enter__(self):
        _require_db()
        self.conn = _db.connect(row_dicts=True)
        return self.conn

    def __exit__(self, *exc):
        try:
            self.conn.close()
        except Exception:
            pass
        return False


def _read():
    return _ReadConn()


# ===========================================================================
#  background writer thread
# ===========================================================================

_STOP = object()
_write_queue = queue.Queue()
_writer_thread = None
_writer_lock = threading.Lock()


class _WriteJob:
    __slots__ = ("fn", "label", "wait", "event", "result")

    def __init__(self, fn, label, wait):
        self.fn = fn
        self.label = label
        self.wait = wait
        self.event = threading.Event() if wait else None
        self.result = None


def _log(msg):
    print(f"  [db] {msg}", file=sys.stderr)


def _writer_loop():
    try:
        conn = _db.connect(row_dicts=True, isolation_level=None)
        _db.enable_wal(conn)
    except Exception as exc:  # pragma: no cover
        _log(f"writer could not open a connection: {exc}")
        return
    try:
        while True:
            job = _write_queue.get()
            try:
                if job is _STOP:
                    return
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    result = job.fn(conn)
                    if isinstance(result, dict) and result.get("ok") is False:
                        conn.rollback()
                    else:
                        conn.commit()
                    job.result = result
                except Exception as exc:  # noqa: BLE001
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    job.result = {"ok": False,
                                  "error": f"{type(exc).__name__}: {exc}",
                                  "where": job.label}
                    if not job.wait:
                        _log(f"[{job.label}] write failed: {exc}")
                finally:
                    if job.event is not None:
                        job.event.set()
            finally:
                _write_queue.task_done()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _ensure_writer():
    global _writer_thread
    with _writer_lock:
        if _writer_thread is not None and _writer_thread.is_alive():
            return
        _writer_thread = threading.Thread(
            target=_writer_loop, name="db-writer", daemon=True)
        _writer_thread.start()


def _submit(fn, label, *, wait) -> dict:
    _require_db()
    _ensure_writer()
    job = _WriteJob(fn, label, wait)
    _write_queue.put(job)
    if not wait:
        return {"ok": True, "queued": True}
    if not job.event.wait(timeout=_WRITE_TIMEOUT_S):
        return {"ok": False, "error": "db writer timeout", "where": label}
    if isinstance(job.result, dict):
        return job.result
    return {"ok": False, "error": "db writer returned no result", "where": label}


def shutdown(timeout=3.0):
    """Flush pending writes and stop the background writer thread."""
    global _writer_thread
    with _writer_lock:
        thread = _writer_thread
        if thread is None or not thread.is_alive():
            _writer_thread = None
            return {"ok": True, "note": "writer was not running"}
    _write_queue.put(_STOP)
    thread.join(timeout=timeout)
    stopped = not thread.is_alive()
    with _writer_lock:
        if stopped:
            _writer_thread = None
    return {"ok": True, "flushed": stopped,
            "pending": _write_queue.qsize()}


# ===========================================================================
#  PATIENTS
# ===========================================================================

@_safe
def find_patient_by_name_dob(name, dob):
    """Verify identity by full name and date of birth (YYYY-MM-DD) — the only check that unlocks medical data."""
    # Whitespace-normalise + case-fold the spoken name: collapse internal runs
    # of whitespace and trim, so "  rahul   sharma " matches "Rahul Sharma".
    name = re.sub(r"\s+", " ", (name or "")).strip()
    dob = _norm_date(dob)
    if not name or not _ISO_DATE_RE.match(dob):
        return {"ok": False,
                "error": "name and dob ('YYYY-MM-DD') are both required",
                "where": "find_patient_by_name_dob"}
    with _read() as conn:
        # Identity must be EXACT: the full name (case-insensitive, whitespace-
        # normalised) and the date of birth must both match. A substring match
        # here would let "John" verify as "Johnson", which is unsafe for the
        # one check that unlocks medical data.
        rows = conn.execute(
            "SELECT patient_id, mrn, full_name, date_of_birth, preferred_language, gender "
            "FROM patients "
            "WHERE date_of_birth = ? "
            "  AND lower(trim(full_name)) = lower(?) "
            "ORDER BY full_name",
            (dob, name),
        ).fetchall()
    return {"ok": True, "matches": rows, "count": len(rows)}


@_safe
def find_patients_by_phone(phone):
    """List every patient linked to a phone number (a lookup hint only, never proof of identity)."""
    digits = _norm_phone(phone)
    if not digits:
        return {"ok": False, "error": "phone is required",
                "where": "find_patients_by_phone"}
    with _read() as conn:
        rows = conn.execute(
            "SELECT patient_id, mrn, full_name, date_of_birth, preferred_language, "
            "       label, is_primary "
            "FROM v_phone_lookup WHERE phone_number = ? "
            "ORDER BY is_primary DESC, full_name",
            (digits,),
        ).fetchall()
    return {"ok": True, "matches": rows, "count": len(rows)}


@_safe
def get_patient_summary(patient_id):
    """One-call snapshot of a patient: demographics, active conditions, allergies, active meds, next appointment, balance."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_patient_summary")
    with _read() as conn:
        patient = conn.execute(
            "SELECT patient_id, mrn, full_name, date_of_birth, preferred_language, "
            "       gender, email FROM patients WHERE patient_id = ?", (pid,)).fetchone()
        if not patient:
            return {"ok": True, "found": False, "patient_id": pid}
        conditions = conn.execute(
            "SELECT name FROM conditions "
            "WHERE patient_id = ? AND status IN ('active','in remission') "
            "ORDER BY onset_date DESC", (pid,)).fetchall()
        allergies = conn.execute(
            "SELECT substance, severity FROM allergies WHERE patient_id = ?", (pid,)).fetchall()
        meds = conn.execute(
            "SELECT drug_name, dose, frequency, refills_remaining "
            "FROM prescriptions WHERE patient_id = ? AND status = 'active' "
            "ORDER BY drug_name", (pid,)).fetchall()
        next_appt = conn.execute(
            "SELECT a.appointment_id, d.full_name AS doctor_name, "
            "       a.appt_date AS slot_date, a.appt_time AS slot_time, a.reason "
            "FROM appointments a "
            "JOIN doctors d ON d.doctor_id = a.doctor_id "
            "WHERE a.patient_id = ? AND a.status = 'booked' "
            "  AND a.appt_date >= date('now') "
            "ORDER BY a.appt_date, a.appt_time LIMIT 1", (pid,)).fetchone()
        balance = conn.execute(
            "SELECT COALESCE(SUM(balance), 0) AS b FROM v_outstanding_balance "
            "WHERE patient_id = ? AND balance > 0", (pid,)).fetchone()
    return {
        "ok": True, "found": True, "patient": patient,
        "active_conditions": [c["name"] for c in conditions],
        "allergies": [_fmt_allergy(a) for a in allergies],
        "active_prescriptions": meds,
        "next_appointment": next_appt,
        "outstanding_balance": round(balance["b"] or 0, 2),
    }


@_safe
def get_active_conditions(patient_id):
    """List a patient's active (not resolved) medical conditions. Staff-entered only — never caller claims."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_active_conditions")
    with _read() as conn:
        rows = conn.execute(
            "SELECT condition_id, name, icd10_code, status, onset_date "
            "FROM conditions "
            "WHERE patient_id = ? AND status IN ('active','in remission') "
            "ORDER BY onset_date DESC", (pid,)).fetchall()
    return {"ok": True, "conditions": rows, "count": len(rows)}


@_safe
def get_allergies(patient_id):
    """List a patient's recorded allergies with severity. Staff-entered only — never caller claims."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_allergies")
    with _read() as conn:
        rows = conn.execute(
            "SELECT allergy_id, substance, reaction, severity, noted_date "
            "FROM allergies WHERE patient_id = ? "
            "ORDER BY CASE severity WHEN 'life-threatening' THEN 0 WHEN 'severe' THEN 1 "
            "                       WHEN 'moderate' THEN 2 WHEN 'mild' THEN 3 ELSE 4 END, "
            "         substance", (pid,)).fetchall()
    return {"ok": True, "allergies": rows, "count": len(rows)}


@_safe
def register_patient(full_name, date_of_birth, phone="",
                     preferred_language="English", email="", call_id=""):
    """Register a brand-new patient (full name + date of birth, optional phone). Use when the caller is not already in the system."""
    name = (full_name or "").strip()
    dob = _norm_date(date_of_birth)
    if not name or not _ISO_DATE_RE.match(dob):
        return {"ok": False,
                "error": "full_name and a valid date_of_birth (YYYY-MM-DD) are required",
                "where": "register_patient"}
    try:
        d = datetime.date.fromisoformat(dob)
    except ValueError:
        return {"ok": False, "error": "bad_dob", "where": "register_patient"}
    if d > datetime.date.today():
        return {"ok": False, "error": "dob_in_future",
                "message": "Date of birth cannot be in the future.",
                "where": "register_patient"}
    if d.year < 1900:
        return {"ok": False, "error": "dob_implausible", "where": "register_patient"}

    ph = _norm_phone(phone)
    lang = (preferred_language or "English").strip() or "English"
    email_in = (email or "").strip()
    email_norm = _normalize_spoken_email(email_in)
    # keep the email only if it looks valid; otherwise register anyway and flag it
    email = email_norm if _EMAIL_RE.match(email_norm) else None
    email_rejected = bool(email_in) and email is None
    cid = (call_id or "").strip() or None

    def _job(conn):
        existing = conn.execute(
            "SELECT patient_id FROM patients "
            "WHERE lower(full_name) = lower(?) AND date_of_birth = ?",
            (name, dob)).fetchone()
        if existing:
            pid = existing["patient_id"]
            created = False
            if email:
                conn.execute("UPDATE patients SET email = COALESCE(email, ?) "
                             "WHERE patient_id = ?", (email, pid))
        else:
            cur = conn.execute(
                "INSERT INTO patients (full_name, date_of_birth, preferred_language, email) "
                "VALUES (?, ?, ?, ?)", (name, dob, lang, email))
            pid = cur.lastrowid
            conn.execute("UPDATE patients SET mrn = ? WHERE patient_id = ?",
                         (f"MRN-NEW-{pid:06d}", pid))
            created = True
        if ph:
            conn.execute(
                "INSERT OR IGNORE INTO patient_phones "
                "  (patient_id, phone_number, label, is_primary) VALUES (?, ?, 'mobile', 1)",
                (pid, ph))
        if cid and conn.execute(
                "SELECT 1 FROM call_logs WHERE call_id = ?", (cid,)).fetchone():
            conn.execute(
                "UPDATE call_logs SET patient_id = ?, verified = 1, "
                "       verification_method = 'registration' WHERE call_id = ?",
                (pid, cid))
        row = conn.execute(
            "SELECT mrn, email FROM patients WHERE patient_id = ?", (pid,)).fetchone()
        out = {"ok": True, "patient_id": pid, "mrn": row["mrn"], "full_name": name,
               "date_of_birth": dob, "email": row["email"],
               "note": "registered" if created else "patient already on file"}
        if not row["email"]:
            out["email_status"] = ("invalid email — ask again and call set_patient_email"
                                   if email_rejected else
                                   "no email captured — ask for one and call set_patient_email")
        return out

    return _submit(_job, "register_patient", wait=True)


@_safe
def get_current_datetime():
    """Return today's date, day of week, current time, and whether the hospital is open now."""
    return hospital_config.current_datetime_dict()


# ===========================================================================
#  SCHEDULE
# ===========================================================================

_TIME_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap]\.?\s?m\.?)?\s*$", re.IGNORECASE)


def _norm_time(value):
    """Accept '9', '9:00', '09:00', '2pm', '2:30 PM', '14:00' -> 'HH:MM' 24-hour."""
    if not value:
        return ""
    m = _TIME_RE.match(str(value))
    if not m:
        return ""
    h = int(m.group(1))
    mm = int(m.group(2) or 0)
    ap = (m.group(3) or "").lower().replace(".", "").replace(" ", "")
    if ap == "pm" and h != 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mm <= 59):
        return ""
    return f"{h:02d}:{mm:02d}"


def _resolve_doctor(conn, doctor_id, doctor_name):
    """Return (row|None, error_dict|None). Row has doctor_id, full_name."""
    did = _as_int(doctor_id) or 0
    dn = (doctor_name or "").strip()
    if did:
        row = conn.execute(
            "SELECT doctor_id, full_name FROM doctors WHERE doctor_id = ? AND active = 1",
            (did,)).fetchone()
        return (row, None) if row else (None, {"error": "doctor_not_found"})
    if not dn:
        return None, {"error": "doctor_name or doctor_id is required"}
    rows = conn.execute(
        "SELECT doctor_id, full_name FROM doctors "
        "WHERE lower(full_name) LIKE '%' || lower(?) || '%' AND active = 1", (dn,)).fetchall()
    if len(rows) == 1:
        return rows[0], None
    if not rows:
        return None, {"error": "doctor_not_found"}
    return None, {"error": "ambiguous_doctor",
                  "candidates": [r["full_name"] for r in rows]}


def _slot_guard(date_str, time_str):
    """(date, time, error_dict|None) after normalising + past/hours check."""
    d = _norm_date(date_str)
    t = _norm_time(time_str)
    if not _ISO_DATE_RE.match(d) or not t:
        return d, t, {"error": "date (YYYY-MM-DD) and time (HH:MM) are required"}
    try:
        datetime.date.fromisoformat(d)
    except ValueError:
        return d, t, {"error": "bad_date"}
    ok, rc = hospital_config.slot_is_bookable(d, t)
    if not ok:
        msg = ("That appointment time has already passed." if rc == "slot_in_past"
               else "That time is outside the hospital's opening hours.")
        return d, t, {"error": rc, "message": msg}
    return d, t, None


@_safe
def find_open_slots(doctor_name="", specialty="", date="", days_ahead=14,
                    limit=5, include_past=False):
    """Find bookable appointment slots over the coming days, projected from each doctor's weekly schedule (excludes past times, out-of-hours, and already-booked). Filter by doctor name, specialty, or a specific date (YYYY-MM-DD)."""
    dn = (doctor_name or "").strip().lower()
    sp = (specialty or "").strip().lower()
    only_date = _norm_date(date) if (date or "").strip() else ""
    lim = max(1, min(_as_int(limit) or 5, 50))
    horizon = max(1, min(_as_int(days_ahead) or 14, 60))

    sql = ("SELECT doctor_id, doctor_name, specialty, department, weekday, "
           "       slot_time, duration_min FROM v_doctor_schedule")
    conds, params = [], []
    if dn:
        conds.append("lower(doctor_name) LIKE '%' || ? || '%'")
        params.append(dn)
    if sp:
        conds.append("lower(coalesce(specialty, '')) LIKE '%' || ? || '%'")
        params.append(sp)
    if conds:
        sql += " WHERE " + " AND ".join(conds)

    with _read() as conn:
        schedules = conn.execute(sql, params).fetchall()
        booked = conn.execute(
            "SELECT doctor_id, appt_date, appt_time FROM appointments "
            "WHERE status IN ('booked','completed') AND appt_date >= date('now')"
        ).fetchall()

    taken = {(b["doctor_id"], b["appt_date"], b["appt_time"]) for b in booked}
    by_weekday = {}
    for s in schedules:
        by_weekday.setdefault(s["weekday"], []).append(s)

    today = datetime.date.today()
    out = []
    for offset in range(0, horizon + 1):
        d = today + datetime.timedelta(days=offset)
        ds = d.isoformat()
        if only_date and ds != only_date:
            continue
        for s in by_weekday.get(d.weekday(), []):
            t = s["slot_time"]
            if (s["doctor_id"], ds, t) in taken:
                continue
            if not include_past and not hospital_config.slot_is_bookable(ds, t)[0]:
                continue
            out.append({
                "doctor_id": s["doctor_id"],
                "doctor_name": s["doctor_name"],
                "specialty": s["specialty"],
                "department": s["department"],
                "weekday": hospital_config.WEEKDAY_NAMES[d.weekday()],
                "slot_date": ds,
                "slot_time": t,
                "duration_min": s["duration_min"],
            })

    out.sort(key=lambda r: (r["slot_date"], r["slot_time"], r["doctor_name"]))
    out = out[:lim]
    return {"ok": True, "slots": out, "count": len(out)}


@_safe
def book_appointment(patient_id, date="", time="", doctor_name="", doctor_id=0,
                     reason="", call_id=""):
    """Book an appointment for a patient with a doctor on a date (YYYY-MM-DD) and time (HH:MM). The doctor must have that weekday/time in their schedule; the time must be in the future, within opening hours, and free."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("book_appointment")
    d, t, err = _slot_guard(date, time)
    if err:
        err.update({"where": "book_appointment", "date": d, "time": t})
        return {"ok": False, **err}
    weekday = datetime.date.fromisoformat(d).weekday()
    reason = (reason or "").strip() or None
    cid = (call_id or "").strip() or None

    def _job(conn):
        patient = conn.execute(
            "SELECT full_name, email FROM patients WHERE patient_id = ?", (pid,)).fetchone()
        if not patient:
            return {"ok": False, "error": "patient_not_found", "patient_id": pid,
                    "where": "book_appointment"}
        doc, derr = _resolve_doctor(conn, doctor_id, doctor_name)
        if derr:
            return {"ok": False, "where": "book_appointment", **derr}
        dcid = doc["doctor_id"]
        if not conn.execute(
                "SELECT 1 FROM doctor_schedules WHERE doctor_id = ? AND weekday = ? "
                "AND slot_time = ? AND active = 1", (dcid, weekday, t)).fetchone():
            return {"ok": False, "error": "not_in_schedule",
                    "message": (f"{doc['full_name']} is not available on "
                                f"{hospital_config.WEEKDAY_NAMES[weekday]} at {t}."),
                    "where": "book_appointment"}
        if conn.execute(
                "SELECT 1 FROM appointments WHERE doctor_id = ? AND appt_date = ? "
                "AND appt_time = ? AND status IN ('booked','completed')",
                (dcid, d, t)).fetchone():
            return {"ok": False, "error": "slot_taken", "date": d, "time": t,
                    "where": "book_appointment"}
        try:
            cur = conn.execute(
                "INSERT INTO appointments "
                "  (patient_id, doctor_id, appt_date, appt_time, status, reason, "
                "   booked_via, call_id) "
                "VALUES (?, ?, ?, ?, 'booked', ?, 'voice-agent', ?)",
                (pid, dcid, d, t, reason, cid))
        except sqlite3.IntegrityError:
            return {"ok": False, "error": "slot_taken", "date": d, "time": t,
                    "where": "book_appointment"}
        dept = conn.execute(
            "SELECT dep.name AS department FROM doctors dr "
            "LEFT JOIN departments dep ON dep.department_id = dr.department_id "
            "WHERE dr.doctor_id = ?", (dcid,)).fetchone()
        return {"ok": True, "appointment_id": cur.lastrowid, "patient_id": pid,
                "doctor_name": doc["full_name"],
                "department": dept["department"] if dept else None,
                "slot_date": d, "slot_time": t,
                "weekday": hospital_config.WEEKDAY_NAMES[weekday],
                "patient_name": patient["full_name"],
                "patient_email": patient["email"]}

    return _submit(_job, "book_appointment", wait=True)


@_safe
def cancel_appointment(appointment_id, call_id="", patient_id=0):
    """Cancel a booked appointment. That doctor / date / time becomes available again.

    When a valid caller `patient_id` is supplied the appointment must belong to
    that patient (defense-in-depth; the proposal layer also checks ownership).
    """
    aid = _as_int(appointment_id)
    if not aid:
        return {"ok": False, "error": "appointment_id is required",
                "where": "cancel_appointment"}
    owner_pid = _as_pid(patient_id)
    call_id = (call_id or "").strip() or None

    def _job(conn):
        appt = conn.execute(
            "SELECT appointment_id, patient_id, doctor_id, appt_date, appt_time, status "
            "FROM appointments WHERE appointment_id = ?", (aid,)).fetchone()
        if not appt:
            return {"ok": False, "error": "appointment_not_found",
                    "appointment_id": aid, "where": "cancel_appointment"}
        if owner_pid is not None and appt["patient_id"] != owner_pid:
            return _not_owner(aid, "cancel_appointment")
        if appt["status"] == "cancelled":
            return {"ok": False, "error": "already_cancelled",
                    "appointment_id": aid, "where": "cancel_appointment"}
        conn.execute(
            "UPDATE appointments SET status = 'cancelled', cancelled_at = ?, "
            "       call_id = COALESCE(?, call_id) WHERE appointment_id = ?",
            (_now(), call_id, aid))
        doc = conn.execute(
            "SELECT full_name FROM doctors WHERE doctor_id = ?", (appt["doctor_id"],)).fetchone()
        return {"ok": True, "appointment_id": aid,
                "doctor_name": doc["full_name"] if doc else None,
                "slot_date": appt["appt_date"], "slot_time": appt["appt_time"],
                "note": "cancelled; that time is available again"}

    return _submit(_job, "cancel_appointment", wait=True)


@_safe
def reschedule_appointment(appointment_id, new_date="", new_time="", call_id="", patient_id=0):
    """Move a booked appointment to a new date (YYYY-MM-DD) and time (HH:MM) with the same doctor. Fails cleanly if the new time is taken or not in that doctor's schedule.

    When a valid caller `patient_id` is supplied the appointment must belong to
    that patient (defense-in-depth; the proposal layer also checks ownership).
    """
    aid = _as_int(appointment_id)
    if not aid:
        return {"ok": False, "error": "appointment_id is required",
                "where": "reschedule_appointment"}
    d, t, err = _slot_guard(new_date, new_time)
    if err:
        err.update({"where": "reschedule_appointment", "date": d, "time": t})
        return {"ok": False, **err}
    weekday = datetime.date.fromisoformat(d).weekday()
    owner_pid = _as_pid(patient_id)
    cid = (call_id or "").strip() or None

    def _job(conn):
        appt = conn.execute(
            "SELECT appointment_id, patient_id, doctor_id, appt_date, appt_time, status "
            "FROM appointments WHERE appointment_id = ?", (aid,)).fetchone()
        if not appt:
            return {"ok": False, "error": "appointment_not_found",
                    "appointment_id": aid, "where": "reschedule_appointment"}
        if owner_pid is not None and appt["patient_id"] != owner_pid:
            return _not_owner(aid, "reschedule_appointment")
        if appt["status"] != "booked":
            return {"ok": False, "error": "not_booked", "status": appt["status"],
                    "where": "reschedule_appointment"}
        dcid = appt["doctor_id"]
        if d == appt["appt_date"] and t == appt["appt_time"]:
            return {"ok": True, "appointment_id": aid, "slot_date": d, "slot_time": t,
                    "note": "already at that date and time"}
        doc = conn.execute(
            "SELECT full_name FROM doctors WHERE doctor_id = ?", (dcid,)).fetchone()
        if not conn.execute(
                "SELECT 1 FROM doctor_schedules WHERE doctor_id = ? AND weekday = ? "
                "AND slot_time = ? AND active = 1", (dcid, weekday, t)).fetchone():
            return {"ok": False, "error": "not_in_schedule",
                    "message": (f"{doc['full_name'] if doc else 'That doctor'} is not "
                                f"available on {hospital_config.WEEKDAY_NAMES[weekday]} at {t}."),
                    "where": "reschedule_appointment"}
        if conn.execute(
                "SELECT 1 FROM appointments WHERE doctor_id = ? AND appt_date = ? "
                "AND appt_time = ? AND status IN ('booked','completed') "
                "AND appointment_id <> ?", (dcid, d, t, aid)).fetchone():
            return {"ok": False, "error": "slot_taken", "date": d, "time": t,
                    "where": "reschedule_appointment"}
        try:
            conn.execute(
                "UPDATE appointments SET appt_date = ?, appt_time = ?, "
                "       call_id = COALESCE(?, call_id) WHERE appointment_id = ?",
                (d, t, cid, aid))
        except sqlite3.IntegrityError:
            return {"ok": False, "error": "slot_taken", "date": d, "time": t,
                    "where": "reschedule_appointment"}
        return {"ok": True, "appointment_id": aid,
                "doctor_name": doc["full_name"] if doc else None,
                "from_date": appt["appt_date"], "from_time": appt["appt_time"],
                "slot_date": d, "slot_time": t,
                "weekday": hospital_config.WEEKDAY_NAMES[weekday]}

    return _submit(_job, "reschedule_appointment", wait=True)


@_safe
def get_patient_appointments(patient_id, include_past=False):
    """List a patient's appointments — upcoming booked ones by default, or every appointment if include_past is true."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_patient_appointments")
    sql = (
        "SELECT a.appointment_id, a.status, a.reason, a.booked_via, "
        "       d.full_name AS doctor_name, "
        "       a.appt_date AS slot_date, a.appt_time AS slot_time "
        "FROM appointments a "
        "JOIN doctors d ON d.doctor_id = a.doctor_id "
        "WHERE a.patient_id = ? ")
    if not include_past:
        sql += "AND a.status = 'booked' AND a.appt_date >= date('now') "
    sql += "ORDER BY a.appt_date, a.appt_time"
    with _read() as conn:
        rows = conn.execute(sql, (pid,)).fetchall()
    return {"ok": True, "appointments": rows, "count": len(rows)}


@_safe
def set_patient_email(patient_id, email):
    """Save or update a patient's email address (used to send appointment confirmations). Confirm the spelling with the caller first."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("set_patient_email")
    raw = (email or "").strip()
    e = _normalize_spoken_email(raw)
    if not _EMAIL_RE.match(e):
        return {"ok": False, "error": "invalid_email",
                "heard": raw, "parsed": e,
                "message": f"'{e or raw}' is not a valid email address — ask the "
                           f"caller to repeat it, letter by letter.",
                "where": "set_patient_email"}

    def _job(conn):
        if not conn.execute("SELECT 1 FROM patients WHERE patient_id = ?", (pid,)).fetchone():
            return {"ok": False, "error": "patient_not_found", "patient_id": pid,
                    "where": "set_patient_email"}
        conn.execute("UPDATE patients SET email = ? WHERE patient_id = ?", (e, pid))
        return {"ok": True, "patient_id": pid, "email": e,
                "message": f"Saved the email as {e}."}

    return _submit(_job, "set_patient_email", wait=True)


@_safe
def mark_confirmation_sent(appointment_id):
    """Record that an appointment-confirmation email was sent (fire-and-forget)."""
    aid = _as_int(appointment_id)
    if not aid:
        return {"ok": False, "error": "appointment_id is required",
                "where": "mark_confirmation_sent"}

    def _job(conn):
        conn.execute(
            "UPDATE appointments SET confirmation_sent_at = ? WHERE appointment_id = ?",
            (_now(), aid))
        return {"ok": True, "appointment_id": aid}

    return _submit(_job, "mark_confirmation_sent", wait=False)


# ===========================================================================
#  CLINICAL
# ===========================================================================

@_safe
def get_releasable_results(patient_id):
    """Lab results that may be read to the patient (doctor-reviewed, not critical). Others are returned marked 'withheld'."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_releasable_results")
    with _read() as conn:
        releasable = conn.execute(
            "SELECT order_id, test_name, result_value AS value, result_text, unit, "
            "       normal_low, normal_high, abnormal_flag AS flag, resulted_date "
            "FROM v_releasable_results WHERE patient_id = ? "
            "ORDER BY resulted_date DESC", (pid,)).fetchall()
        withheld = conn.execute(
            "SELECT t.name AS test_name, o.resulted_date "
            "FROM test_orders o JOIN test_catalog t ON t.test_code = o.test_code "
            "WHERE o.patient_id = ? AND o.resulted_date IS NOT NULL "
            "  AND o.order_id NOT IN "
            "      (SELECT order_id FROM v_releasable_results WHERE patient_id = ?) "
            "ORDER BY o.resulted_date DESC", (pid, pid)).fetchall()
    for r in releasable:
        r["status"] = "releasable"
    withheld_out = [
        {"test_name": w["test_name"], "resulted_date": w["resulted_date"],
         "status": "withheld",
         "message": "Your doctor will discuss this result with you."}
        for w in withheld
    ]
    return {"ok": True, "results": releasable, "withheld": withheld_out}


@_safe
def get_prescriptions(patient_id, active_only=True):
    """List a patient's prescriptions with dose, frequency, and refills remaining."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_prescriptions")
    sql = (
        "SELECT prescription_id, drug_name, dose, frequency, route, start_date, "
        "       end_date, refills_remaining, last_filled_date, status, refill_requested "
        "FROM prescriptions WHERE patient_id = ? ")
    if active_only:
        sql += "AND status = 'active' "
    sql += "ORDER BY drug_name"
    with _read() as conn:
        rows = conn.execute(sql, (pid,)).fetchall()
    return {"ok": True, "prescriptions": rows, "count": len(rows)}


@_safe
def request_refill(prescription_id, call_id=""):
    """Flag a prescription for a refill request. Does NOT dispense — sets a flag for pharmacy staff."""
    rid = _as_int(prescription_id)
    if not rid:
        return {"ok": False, "error": "prescription_id is required",
                "where": "request_refill"}

    def _job(conn):
        rx = conn.execute(
            "SELECT prescription_id, drug_name, status, refills_remaining, refill_requested "
            "FROM prescriptions WHERE prescription_id = ?", (rid,)).fetchone()
        if not rx:
            return {"ok": False, "error": "prescription_not_found",
                    "prescription_id": rid, "where": "request_refill"}
        if rx["status"] != "active":
            return {"ok": False, "error": "not_active", "status": rx["status"],
                    "drug_name": rx["drug_name"], "where": "request_refill"}
        if rx["refill_requested"]:
            return {"ok": True, "prescription_id": rid, "drug_name": rx["drug_name"],
                    "note": "A refill request is already pending for this prescription."}
        conn.execute(
            "UPDATE prescriptions SET refill_requested = 1, refill_requested_at = ? "
            "WHERE prescription_id = ?", (_now(), rid))
        return {"ok": True, "prescription_id": rid, "drug_name": rx["drug_name"],
                "refills_remaining": rx["refills_remaining"],
                "note": "Refill request sent to pharmacy. This does not dispense medication."}

    return _submit(_job, "request_refill", wait=True)


# ===========================================================================
#  BILLING
# ===========================================================================

@_safe
def get_outstanding_balance(patient_id):
    """Total the patient currently owes across all unpaid bills, with a per-bill breakdown."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_outstanding_balance")
    with _read() as conn:
        bills = conn.execute(
            "SELECT bill_id, billed, paid, balance, due_date, status "
            "FROM v_outstanding_balance WHERE patient_id = ? AND balance > 0 "
            "ORDER BY due_date", (pid,)).fetchall()
    for b in bills:
        b["billed"] = round(b["billed"] or 0, 2)
        b["paid"] = round(b["paid"] or 0, 2)
        b["balance"] = round(b["balance"] or 0, 2)
    total = round(sum(b["balance"] for b in bills), 2)
    return {"ok": True, "total_outstanding": total, "bill_count": len(bills),
            "bills": bills}


@_safe
def get_bill_detail(bill_id):
    """Full breakdown of one bill: line items, payments, and the remaining balance."""
    bid = _as_int(bill_id)
    if not bid:
        return {"ok": False, "error": "bill_id is required", "where": "get_bill_detail"}
    with _read() as conn:
        bill = conn.execute(
            "SELECT bill_id, patient_id, appointment_id, bill_date, due_date, status, "
            "       total_amount FROM bills WHERE bill_id = ?", (bid,)).fetchone()
        if not bill:
            return {"ok": True, "found": False, "bill_id": bid}
        items = conn.execute(
            "SELECT description, cpt_code, quantity, unit_price, amount "
            "FROM bill_items WHERE bill_id = ? ORDER BY item_id", (bid,)).fetchall()
        payments = conn.execute(
            "SELECT amount, method, paid_date, reference "
            "FROM payments WHERE bill_id = ? ORDER BY paid_date", (bid,)).fetchall()
        bal = conn.execute(
            "SELECT balance FROM v_outstanding_balance WHERE bill_id = ?", (bid,)).fetchone()
    if bal:
        balance = round(bal["balance"] or 0, 2)
    else:
        balance = round((bill["total_amount"] or 0) - sum(p["amount"] for p in payments), 2)
    return {"ok": True, "found": True, "bill": bill, "items": items,
            "payments": payments, "balance": balance}


# ===========================================================================
#  INTAKE
# ===========================================================================

@_safe
def save_intake(patient_id, answers):
    """Save a completed pre-visit intake form's answers for a patient."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("save_intake")
    if not isinstance(answers, dict) or not answers:
        return {"ok": False, "error": "answers dict is required",
                "where": "save_intake"}
    raw = json.dumps(answers, default=str)

    def _job(conn):
        if not conn.execute("SELECT 1 FROM patients WHERE patient_id = ?", (pid,)).fetchone():
            return {"ok": False, "error": "patient_not_found", "patient_id": pid,
                    "where": "save_intake"}
        cur = conn.execute(
            "INSERT INTO intake_forms "
            "  (patient_id, reason_for_visit, pain_level, allergies_reported, "
            "   current_medications, insurance_id_provided, raw_answers_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (pid,
             answers.get("reason_for_visit"),
             answers.get("pain_level"),
             answers.get("allergies"),
             answers.get("current_medications"),
             answers.get("insurance_id"),
             raw))
        return {"ok": True, "intake_id": cur.lastrowid}

    return _submit(_job, "save_intake", wait=True)


@_safe
def get_intake(patient_id):
    """Return the most recent intake answers for a patient, or None if there are none."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_intake")
    with _read() as conn:
        row = conn.execute(
            "SELECT raw_answers_json FROM intake_forms "
            "WHERE patient_id = ? ORDER BY submitted_at DESC, intake_id DESC LIMIT 1",
            (pid,)).fetchone()
    if not row or not row["raw_answers_json"]:
        return {"ok": True, "answers": None}
    try:
        answers = json.loads(row["raw_answers_json"])
    except (TypeError, ValueError):
        answers = {"raw": row["raw_answers_json"]}
    return {"ok": True, "answers": answers}


# ===========================================================================
#  CAPACITY
# ===========================================================================

@_safe
def get_bed_availability(ward_name=""):
    """Current bed vacancy per ward (counted live from bed rows, never a stored number)."""
    sql = ("SELECT ward_id, ward_name, floor, total_beds, vacant_beds, occupied_beds "
           "FROM v_bed_availability")
    params = []
    if (ward_name or "").strip():
        sql += " WHERE lower(ward_name) LIKE '%' || lower(?) || '%'"
        params.append(ward_name.strip())
    sql += " ORDER BY ward_name"
    with _read() as conn:
        rows = conn.execute(sql, params).fetchall()
    total_vacant = sum((r["vacant_beds"] or 0) for r in rows)
    return {"ok": True, "wards": rows, "total_vacant": total_vacant}


# ===========================================================================
#  EMERGENCY
# ===========================================================================

@_safe
def log_emergency_case(call_id, level, trigger_keyword="", transcript_excerpt="",
                       patient_id=0, caller_phone="", action_advised=""):
    """Record a detected emergency. patient_id may be 0/unknown — emergency callers are often unverified or family. Fire-and-forget."""
    lvl = _as_int(level)
    if lvl not in (1, 2):
        return {"ok": False, "error": "level must be 1 or 2",
                "where": "log_emergency_case"}
    pid = _as_pid(patient_id)
    call_id = (call_id or "").strip() or None
    phone = _norm_phone(caller_phone) or None
    trigger_keyword = (trigger_keyword or "").strip() or None
    transcript_excerpt = (transcript_excerpt or "").strip() or None
    action_advised = (action_advised or "").strip() or None

    def _job(conn):
        cid = call_id
        if cid and not conn.execute(
                "SELECT 1 FROM call_logs WHERE call_id = ?", (cid,)).fetchone():
            cid = None  # don't let a missing call row lose the emergency record
        conn.execute(
            "INSERT INTO emergency_cases "
            "  (call_id, patient_id, caller_phone, level, trigger_keyword, "
            "   transcript_excerpt, action_advised) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cid, pid, phone, lvl, trigger_keyword, transcript_excerpt, action_advised))
        return {"ok": True}

    return _submit(_job, "log_emergency_case", wait=False)


# ===========================================================================
#  HOSPITAL INFO & ESCALATION
# ===========================================================================

def _resolve_department(conn, department_id=0, department_name=""):
    """Resolve a department by id or fuzzy name match. Returns (row_or_None, err_dict_or_None)."""
    dep_id = _as_int(department_id)
    if dep_id:
        row = conn.execute(
            "SELECT department_id, name, floor, phone_extension FROM departments "
            "WHERE department_id = ?", (dep_id,)).fetchone()
        if not row:
            return None, {"error": "department_not_found", "department_id": dep_id}
        return row, None
    name = (department_name or "").strip()
    if not name:
        return None, None   # no department named — not an error, just optional
    rows = conn.execute(
        "SELECT department_id, name, floor, phone_extension FROM departments "
        "WHERE lower(name) LIKE '%' || lower(?) || '%' ORDER BY name", (name,)).fetchall()
    if not rows:
        return None, {"error": "department_not_found", "department_name": name}
    if len(rows) > 1:
        return None, {"error": "ambiguous_department", "department_name": name,
                       "matches": [r["name"] for r in rows]}
    return rows[0], None


@_safe
def get_department_info(name=""):
    """Look up a hospital department's floor and phone extension by name; leave name blank to list all departments."""
    name = (name or "").strip()
    with _read() as conn:
        if name:
            rows = conn.execute(
                "SELECT department_id, name, floor, phone_extension FROM departments "
                "WHERE lower(name) LIKE '%' || lower(?) || '%' ORDER BY name", (name,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT department_id, name, floor, phone_extension FROM departments "
                "ORDER BY name").fetchall()
    if name and not rows:
        return {"ok": False, "error": "department_not_found", "name": name}
    return {"ok": True, "departments": rows}


@_safe
def get_insurance_summary(patient_id):
    """List the caller's insurance policies on file (provider, member ID, plan, coverage dates) and whether each is currently active by date."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_insurance_summary")
    with _read() as conn:
        rows = conn.execute(
            "SELECT pi.patient_insurance_id, ip.name AS provider_name, "
            "       ip.phone AS provider_phone, pi.member_id, pi.group_number, "
            "       pi.plan_name, pi.coverage_start, pi.coverage_end, pi.is_primary, "
            "       CASE WHEN date('now') >= date(pi.coverage_start) "
            "            AND (pi.coverage_end IS NULL OR date('now') <= date(pi.coverage_end)) "
            "            THEN 1 ELSE 0 END AS active "
            "FROM patient_insurance pi "
            "JOIN insurance_providers ip ON ip.provider_id = pi.provider_id "
            "WHERE pi.patient_id = ? ORDER BY pi.is_primary DESC", (pid,)).fetchall()
    return {"ok": True, "policies": rows, "has_insurance_on_file": len(rows) > 0}


@_safe
def escalate_to_human(call_id, reason="", department_name="", patient_id=0):
    """Log a request to speak with hospital staff instead of continuing with the voice agent, optionally naming a department. Returns that department's phone extension (if resolved) so the caller can be told how to reach a person directly — this does not perform a live call transfer."""
    cid = (call_id or "").strip() or None
    pid = _as_pid(patient_id) or None
    reason = (reason or "").strip() or None

    def _job(conn):
        dep, derr = _resolve_department(conn, department_name=department_name)
        dep_id = dep["department_id"] if dep else None
        c = cid
        if c and not conn.execute(
                "SELECT 1 FROM call_logs WHERE call_id = ?", (c,)).fetchone():
            c = None  # don't let a missing call row lose the escalation record
        cur = conn.execute(
            "INSERT INTO escalations (call_id, patient_id, department_id, reason) "
            "VALUES (?, ?, ?, ?)", (c, pid, dep_id, reason))
        return {"ok": True, "escalation_id": cur.lastrowid,
                "department": dict(dep) if dep else None,
                "department_lookup_error": derr}

    return _submit(_job, "escalate_to_human", wait=True)


# ===========================================================================
#  CALL SESSION
# ===========================================================================

@_safe
def start_call(caller_phone="", call_id=""):
    """Begin a call session. Generates a UUID call_id if none is supplied. Call once when the agent starts."""
    cid = (call_id or "").strip() or str(uuid.uuid4())
    phone = _norm_phone(caller_phone) or None

    def _job(conn):
        existing = conn.execute(
            "SELECT call_id, started_at FROM call_logs WHERE call_id = ?", (cid,)).fetchone()
        if existing:
            return {"ok": True, "call_id": cid, "started_at": existing["started_at"],
                    "note": "call already started"}
        conn.execute(
            "INSERT INTO call_logs (call_id, caller_phone) VALUES (?, ?)", (cid, phone))
        row = conn.execute(
            "SELECT started_at FROM call_logs WHERE call_id = ?", (cid,)).fetchone()
        return {"ok": True, "call_id": cid, "started_at": row["started_at"]}

    return _submit(_job, "start_call", wait=True)


@_safe
def set_call_patient(call_id, patient_id, verified=True):
    """Attach a verified patient to an in-progress call so memory and summaries can be scoped to them."""
    cid = (call_id or "").strip()
    pid = _as_pid(patient_id)
    if not cid or not pid:
        return {"ok": False, "error": "call_id and patient_id are required",
                "where": "set_call_patient"}
    vflag = 1 if verified else 0

    def _job(conn):
        if not conn.execute("SELECT 1 FROM call_logs WHERE call_id = ?", (cid,)).fetchone():
            return {"ok": False, "error": "call_not_found", "call_id": cid,
                    "where": "set_call_patient"}
        if not conn.execute("SELECT 1 FROM patients WHERE patient_id = ?", (pid,)).fetchone():
            return {"ok": False, "error": "patient_not_found", "patient_id": pid,
                    "where": "set_call_patient"}
        conn.execute(
            "UPDATE call_logs SET patient_id = ?, verified = ?, "
            "       verification_method = CASE WHEN ? = 1 THEN 'name_dob' "
            "                                  ELSE verification_method END "
            "WHERE call_id = ?", (pid, vflag, vflag, cid))
        return {"ok": True, "call_id": cid, "patient_id": pid, "verified": bool(verified)}

    return _submit(_job, "set_call_patient", wait=True)


@_safe
def log_turn(call_id, speaker, transcript, intent="", was_interrupted=False, latency_ms=0):
    """Record one conversation turn (caller / agent / system). Fire-and-forget — never blocks the voice path."""
    cid = (call_id or "").strip()
    if not cid:
        return {"ok": False, "error": "call_id is required", "where": "log_turn"}
    if speaker not in ("caller", "agent", "system"):
        return {"ok": False, "error": "speaker must be 'caller', 'agent' or 'system'",
                "where": "log_turn"}
    text = transcript or ""
    intent = (intent or "").strip() or None
    interrupted = 1 if was_interrupted else 0
    lat = _as_int(latency_ms)
    lat = lat if (lat is not None and lat > 0) else None

    def _job(conn):
        if not conn.execute("SELECT 1 FROM call_logs WHERE call_id = ?", (cid,)).fetchone():
            conn.execute("INSERT INTO call_logs (call_id) VALUES (?)", (cid,))
        nxt = conn.execute(
            "SELECT COALESCE(MAX(turn_index), -1) + 1 AS n FROM call_turns "
            "WHERE call_id = ?", (cid,)).fetchone()["n"]
        conn.execute(
            "INSERT INTO call_turns "
            "  (call_id, turn_index, speaker, transcript, intent, was_interrupted, latency_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cid, nxt, speaker, text, intent, interrupted, lat))
        conn.execute(
            "UPDATE call_logs SET turn_count = turn_count + 1 WHERE call_id = ?", (cid,))
        return {"ok": True, "turn_index": nxt}

    return _submit(_job, "log_turn", wait=False)


@_safe
def log_tool_call(call_id, tool_name, arguments_json="", result_json="",
                  success=True, error="", duration_ms=0, turn_id=0):
    """Record a tool / function invocation made during a call. Fire-and-forget."""
    cid = (call_id or "").strip()
    tool_name = (tool_name or "").strip()
    if not cid or not tool_name:
        return {"ok": False, "error": "call_id and tool_name are required",
                "where": "log_tool_call"}
    args = (arguments_json or "").strip() or None
    res = (result_json or "").strip() or None
    err = (error or "").strip() or None
    dur = _as_int(duration_ms)
    dur = dur if (dur is not None and dur > 0) else None
    tid = _as_int(turn_id)
    tid = tid if (tid is not None and tid > 0) else None
    ok_flag = 1 if success else 0

    def _job(conn):
        if not conn.execute("SELECT 1 FROM call_logs WHERE call_id = ?", (cid,)).fetchone():
            conn.execute("INSERT INTO call_logs (call_id) VALUES (?)", (cid,))
        real_tid = tid
        if real_tid is not None and not conn.execute(
                "SELECT 1 FROM call_turns WHERE turn_id = ?", (real_tid,)).fetchone():
            real_tid = None
        conn.execute(
            "INSERT INTO call_tool_calls "
            "  (call_id, turn_id, tool_name, arguments_json, result_json, success, "
            "   error, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, real_tid, tool_name, args, res, ok_flag, err, dur))
        return {"ok": True}

    return _submit(_job, "log_tool_call", wait=False)


@_safe
def end_call(call_id, end_reason="caller_hung_up"):
    """Close a call session: set ended_at + end_reason and compute duration_s. Call on hang-up or shutdown."""
    cid = (call_id or "").strip()
    if not cid:
        return {"ok": False, "error": "call_id is required", "where": "end_call"}
    reason = (end_reason or "").strip() or "caller_hung_up"

    def _job(conn):
        row = conn.execute(
            "SELECT call_id, started_at, ended_at, end_reason, turn_count "
            "FROM call_logs WHERE call_id = ?",
            (cid,)).fetchone()
        if not row:
            return {"ok": False, "error": "call_not_found", "call_id": cid,
                    "where": "end_call"}
        if row["ended_at"]:
            dur = conn.execute(
                "SELECT CAST((julianday(?) - julianday(?)) * 86400 AS INTEGER) AS d",
                (row["ended_at"], row["started_at"])).fetchone()
            return {"ok": True, "call_id": cid, "ended_at": row["ended_at"],
                    "end_reason": row["end_reason"], "turn_count": row["turn_count"],
                    "duration_s": dur["d"] if dur else None,
                    "note": "call already ended"}
        stamp = _now()
        conn.execute(
            "UPDATE call_logs SET ended_at = ?, end_reason = ? WHERE call_id = ?",
            (stamp, reason, cid))
        dur = conn.execute(
            "SELECT CAST((julianday(?) - julianday(?)) * 86400 AS INTEGER) AS d",
            (stamp, row["started_at"])).fetchone()
        return {"ok": True, "call_id": cid, "ended_at": stamp,
                "end_reason": reason, "turn_count": row["turn_count"],
                "duration_s": dur["d"] if dur else None}

    return _submit(_job, "end_call", wait=True)


@_safe
def save_call_summary(call_id, patient_id, summary, topics="", outcome=""):
    """Store a generated call summary (2-3 sentences) attached to a call, upserting on call_id."""
    cid = (call_id or "").strip()
    text = (summary or "").strip()
    if not cid or not text:
        return {"ok": False, "error": "call_id and summary are required",
                "where": "save_call_summary"}
    pid = _as_pid(patient_id)      # may be None for an unverified caller
    topics = (topics or "").strip() or None
    outcome = (outcome or "").strip() or None

    def _job(conn):
        if not conn.execute("SELECT 1 FROM call_logs WHERE call_id = ?", (cid,)).fetchone():
            return {"ok": False, "error": "call_not_found", "call_id": cid,
                    "where": "save_call_summary"}
        conn.execute(
            "INSERT INTO call_summaries (call_id, patient_id, summary, topics, outcome) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(call_id) DO UPDATE SET "
            "  patient_id = excluded.patient_id, summary = excluded.summary, "
            "  topics = excluded.topics, outcome = excluded.outcome",
            (cid, pid, text, topics, outcome))
        return {"ok": True, "call_id": cid, "patient_id": pid}

    return _submit(_job, "save_call_summary", wait=True)


# ===========================================================================
#  MEMORY
# ===========================================================================

def _render_context(ctx):
    """Compact (~100 word) prose block for the system prompt."""
    if not ctx.get("verified"):
        bits = ["Caller is NOT verified — share no medical information until identity "
                "is confirmed by full name and date of birth."]
        if ctx.get("rolling_profile"):
            bits.append("Notes from earlier calls: " + ctx["rolling_profile"])
        if ctx.get("usable_facts"):
            bits.append("Known preferences: " + "; ".join(ctx["usable_facts"]) + ".")
        if not ctx.get("rolling_profile") and not ctx.get("usable_facts"):
            bits.append("There is no prior record for this phone number.")
        return " ".join(bits)

    p = ctx["patient"]
    parts = [f'Patient: {p["full_name"]} (verified). Language: {ctx["language"]}.']
    # Placed early (right after identity) so it survives the 120-word cap below
    # — losing this note is worse than losing an older recent-summary line.
    if ctx.get("incomplete_call_today"):
        ic = ctx["incomplete_call_today"]
        parts.append(
            f"IMPORTANT: earlier today at {ic['started_at'][11:16]} this patient's "
            f"call ended early due to a technical error before finishing. What was "
            f"happening: {ic['summary']} Proactively mention this after verifying "
            f"them and offer to continue from there."
        )
    if ctx["active_conditions"]:
        parts.append("Active conditions: " + ", ".join(ctx["active_conditions"]) + ".")
    if ctx["allergies"]:
        parts.append("Allergies: " + ", ".join(ctx["allergies"]) + ".")
    if ctx["rolling_profile"]:
        parts.append("Profile: " + ctx["rolling_profile"])
    if ctx["recent_summaries"]:
        parts.append("Recent calls: " + " | ".join(ctx["recent_summaries"]))
    if ctx.get("usable_facts"):
        parts.append("Preferences: " + "; ".join(ctx["usable_facts"]) + ".")
    text = " ".join(parts)
    words = text.split()
    if len(words) > 120:
        text = " ".join(words[:120]) + " …"
    return text


@_safe
def get_call_context(patient_id=0, phone="", max_summaries=3):
    """Build the compact memory block for the system prompt: identity, language, conditions, allergies, rolling profile, recent call summaries. Clinical fields only when patient_id is set (verified)."""
    pid = _as_pid(patient_id)
    ph = _norm_phone(phone)
    n = max(0, min(_as_int(max_summaries) or 3, 10))
    if not pid and not ph:
        return {"ok": False, "error": "patient_id or phone is required",
                "where": "get_call_context"}

    with _read() as conn:
        if not pid:
            prof = conn.execute(
                "SELECT profile_text FROM patient_profile "
                "WHERE patient_id IS NULL AND phone = ?", (ph,)).fetchone()
            facts = conn.execute(
                "SELECT fact_text, as_of, is_stale FROM v_usable_facts "
                "WHERE patient_id IS NULL AND phone = ? AND is_clinical = 0", (ph,)).fetchall()
            ctx = {
                "ok": True, "verified": False, "patient": None, "language": "English",
                "active_conditions": [], "allergies": [], "prescriptions": [],
                "rolling_profile": prof["profile_text"] if prof else "",
                "recent_summaries": [],
                "usable_facts": [f["fact_text"] for f in facts if not f["is_stale"]],
                "stale_facts": [{"fact_text": f["fact_text"], "as_of": f["as_of"]}
                                for f in facts if f["is_stale"]],
            }
            ctx["context_text"] = _render_context(ctx)
            return ctx

        patient = conn.execute(
            "SELECT patient_id, mrn, full_name, date_of_birth, preferred_language "
            "FROM patients WHERE patient_id = ?", (pid,)).fetchone()
        if not patient:
            return {"ok": False, "error": "patient_not_found", "patient_id": pid,
                    "where": "get_call_context"}
        conditions = conn.execute(
            "SELECT name FROM conditions WHERE patient_id = ? "
            "AND status IN ('active','in remission') ORDER BY onset_date DESC", (pid,)).fetchall()
        allergies = conn.execute(
            "SELECT substance, severity FROM allergies WHERE patient_id = ?", (pid,)).fetchall()
        meds = conn.execute(
            "SELECT drug_name, dose FROM prescriptions "
            "WHERE patient_id = ? AND status = 'active' ORDER BY drug_name", (pid,)).fetchall()
        prof = conn.execute(
            "SELECT profile_text FROM patient_profile WHERE patient_id = ?", (pid,)).fetchone()
        summaries = conn.execute(
            "SELECT summary, outcome, created_at FROM v_recent_context "
            "WHERE patient_id = ? AND recency_rank <= ? ORDER BY recency_rank", (pid, n)).fetchall()
        facts = conn.execute(
            "SELECT fact_text, as_of, is_stale FROM v_usable_facts WHERE patient_id = ?",
            (pid,)).fetchall()
        claims = conn.execute(
            "SELECT fact_text FROM v_unconfirmed_clinical_claims WHERE patient_id = ?",
            (pid,)).fetchall()
        incomplete = conn.execute(
            "SELECT cl.call_id, cl.started_at, cs.summary "
            "FROM call_logs cl LEFT JOIN call_summaries cs ON cs.call_id = cl.call_id "
            "WHERE cl.patient_id = ? AND cl.end_reason = 'error_incomplete' "
            "  AND date(cl.started_at) = date('now') "
            "ORDER BY cl.started_at DESC LIMIT 1", (pid,)).fetchone()

    ctx = {
        "ok": True, "verified": True,
        "patient": {"patient_id": patient["patient_id"],
                    "full_name": patient["full_name"], "mrn": patient["mrn"]},
        "language": patient["preferred_language"] or "English",
        "active_conditions": [c["name"] for c in conditions],
        "allergies": [_fmt_allergy(a) for a in allergies],
        "prescriptions": [f'{m["drug_name"]} {m["dose"] or ""}'.strip() for m in meds],
        "rolling_profile": prof["profile_text"] if prof else "",
        "recent_summaries": [f'{_short_date(s["created_at"])} — {s["summary"]}'
                             for s in summaries],
        "usable_facts": [f["fact_text"] for f in facts if not f["is_stale"]],
        "stale_facts": [{"fact_text": f["fact_text"], "as_of": f["as_of"]}
                        for f in facts if f["is_stale"]],
        "unconfirmed_claims": [c["fact_text"] for c in claims],
        "incomplete_call_today": ({"call_id": incomplete["call_id"],
                                   "started_at": incomplete["started_at"],
                                   "summary": incomplete["summary"] or ""}
                                  if incomplete else None),
    }
    ctx["context_text"] = _render_context(ctx)
    return ctx


@_safe
def get_incomplete_call_today(patient_id):
    """Return this patient's most recent call today that ended early due to a technical error, if any — lets the agent offer to continue where it left off."""
    pid = _as_pid(patient_id)
    if not pid:
        return _need_pid("get_incomplete_call_today")
    with _read() as conn:
        row = conn.execute(
            "SELECT cl.call_id, cl.started_at, cs.summary "
            "FROM call_logs cl LEFT JOIN call_summaries cs ON cs.call_id = cl.call_id "
            "WHERE cl.patient_id = ? AND cl.end_reason = 'error_incomplete' "
            "  AND date(cl.started_at) = date('now') "
            "ORDER BY cl.started_at DESC LIMIT 1", (pid,)).fetchone()
    if not row:
        return {"ok": True, "found": False}
    return {"ok": True, "found": True, "call_id": row["call_id"],
            "started_at": row["started_at"], "summary": row["summary"] or ""}


@_safe
def search_past_calls(query, patient_id=0, limit=5):
    """Full-text search across past call transcripts (FTS5). Scoped to one patient when patient_id is set."""
    tokens = re.findall(r"\w+", query or "")
    if not tokens:
        return {"ok": True, "matches": [], "count": 0}
    fts_query = " ".join(f'"{t}"' for t in tokens)
    pid = _as_pid(patient_id)
    lim = max(1, min(_as_int(limit) or 5, 25))
    sql = (
        "SELECT t.call_id, t.turn_index, t.speaker, t.transcript, "
        "       c.started_at, c.patient_id, "
        "       snippet(call_turns_fts, 0, '[', ']', ' … ', 12) AS snippet "
        "FROM call_turns_fts f "
        "JOIN call_turns t ON t.turn_id = f.rowid "
        "JOIN call_logs c ON c.call_id = t.call_id "
        "WHERE call_turns_fts MATCH ? ")
    params = [fts_query]
    if pid:
        sql += "AND c.patient_id = ? "
        params.append(pid)
    sql += "ORDER BY rank LIMIT ?"
    params.append(lim)
    with _read() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"ok": True, "matches": rows, "count": len(rows)}


@_safe
def upsert_fact(fact_text, patient_id=0, phone="", fact_key="", is_clinical=False,
                confirmed_by_staff=False, source_call_id=""):
    """Save a fact stated on a call. Clinical claims are stored unconfirmed (is_clinical=1, confirmed_by_staff=0) and NEVER written to the clinical tables."""
    text = (fact_text or "").strip()
    if not text:
        return {"ok": False, "error": "fact_text is required", "where": "upsert_fact"}
    pid = _as_pid(patient_id)
    ph = _norm_phone(phone)
    if not pid and not ph:
        return {"ok": False, "error": "patient_id or phone is required",
                "where": "upsert_fact"}
    key = (fact_key or "").strip() or None
    clin = 1 if is_clinical else 0
    conf = 1 if confirmed_by_staff else 0
    src_call = (source_call_id or "").strip() or None
    src_type = "staff" if conf else "call"

    def _job(conn):
        if pid and not conn.execute(
                "SELECT 1 FROM patients WHERE patient_id = ?", (pid,)).fetchone():
            return {"ok": False, "error": "patient_not_found", "patient_id": pid,
                    "where": "upsert_fact"}
        owner_sql = ("patient_id = ?" if pid else "phone = ? AND patient_id IS NULL")
        owner_val = pid if pid else ph
        superseded = []
        if key:
            for row in conn.execute(
                    f"SELECT fact_id FROM patient_facts "
                    f"WHERE {owner_sql} AND fact_key = ? AND superseded = 0",
                    (owner_val, key)).fetchall():
                conn.execute("UPDATE patient_facts SET superseded = 1 WHERE fact_id = ?",
                             (row["fact_id"],))
                superseded.append(row["fact_id"])
        else:
            dup = conn.execute(
                f"SELECT fact_id FROM patient_facts "
                f"WHERE {owner_sql} AND lower(fact_text) = lower(?) AND superseded = 0",
                (owner_val, text)).fetchone()
            if dup:
                conn.execute(
                    "UPDATE patient_facts SET last_confirmed_at = ? WHERE fact_id = ?",
                    (_now(), dup["fact_id"]))
                return {"ok": True, "fact_id": dup["fact_id"],
                        "is_clinical": bool(clin), "confirmed_by_staff": bool(conf),
                        "note": "identical fact already on file — refreshed its date"}
        cur = conn.execute(
            "INSERT INTO patient_facts "
            "  (patient_id, phone, fact_text, fact_key, is_clinical, confirmed_by_staff, "
            "   source, source_call_id, last_confirmed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, None if pid else ph, text, key, clin, conf, src_type, src_call, _now()))
        note = ("Stored as an unconfirmed clinical claim for staff review — "
                "not added to the clinical record."
                if (clin and not conf) else "Saved.")
        return {"ok": True, "fact_id": cur.lastrowid, "is_clinical": bool(clin),
                "confirmed_by_staff": bool(conf),
                "superseded_fact_ids": superseded or None, "note": note}

    return _submit(_job, "upsert_fact", wait=True)


@_safe
def update_patient_profile(profile_text, patient_id=0, phone="", call_id=""):
    """Overwrite the rolling profile (<=150 words, not appended). The previous version is auto-archived to history."""
    text = (profile_text or "").strip()
    if not text:
        return {"ok": False, "error": "profile_text is required",
                "where": "update_patient_profile"}
    pid = _as_pid(patient_id)
    ph = _norm_phone(phone)
    if not pid and not ph:
        return {"ok": False, "error": "patient_id or phone is required",
                "where": "update_patient_profile"}
    words = text.split()
    truncated = len(words) > 150
    if truncated:
        text = " ".join(words[:150])
    wc = len(text.split())
    cid = (call_id or "").strip() or None

    def _job(conn):
        if pid:
            if not conn.execute(
                    "SELECT 1 FROM patients WHERE patient_id = ?", (pid,)).fetchone():
                return {"ok": False, "error": "patient_not_found", "patient_id": pid,
                        "where": "update_patient_profile"}
            existing = conn.execute(
                "SELECT profile_id FROM patient_profile WHERE patient_id = ?", (pid,)).fetchone()
        else:
            existing = conn.execute(
                "SELECT profile_id FROM patient_profile "
                "WHERE phone = ? AND patient_id IS NULL", (ph,)).fetchone()

        if existing:
            conn.execute(
                "UPDATE patient_profile SET profile_text = ?, word_count = ?, "
                "       updated_at = ?, updated_by_call_id = ? WHERE profile_id = ?",
                (text, wc, _now(), cid, existing["profile_id"]))
            action = "updated"
        else:
            conn.execute(
                "INSERT INTO patient_profile "
                "  (patient_id, phone, profile_text, word_count, updated_at, updated_by_call_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (pid, None if pid else ph, text, wc, _now(), cid))
            action = "created"
        return {"ok": True, "action": action, "word_count": wc,
                "truncated_to_150_words": truncated}

    return _submit(_job, "update_patient_profile", wait=True)


# ===========================================================================
#  tool catalogue
# ===========================================================================

_PUBLIC_TOOLS = (
    find_patient_by_name_dob, find_patients_by_phone, get_patient_summary,
    get_active_conditions, get_allergies, register_patient, get_current_datetime,
    find_open_slots, book_appointment, cancel_appointment, reschedule_appointment,
    get_patient_appointments, set_patient_email, mark_confirmation_sent,
    get_releasable_results, get_prescriptions, request_refill,
    get_outstanding_balance, get_bill_detail,
    save_intake, get_intake,
    get_bed_availability,
    log_emergency_case,
    get_department_info, get_insurance_summary, escalate_to_human,
    start_call, set_call_patient, log_turn, log_tool_call, end_call,
    save_call_summary,
    get_call_context, get_incomplete_call_today, search_past_calls,
    upsert_fact, update_patient_profile,
)


def list_tools():
    """Return the catalogue of callable data tools (name, signature, one-line description)."""
    import inspect
    out = []
    for fn in _PUBLIC_TOOLS:
        try:
            sig = str(inspect.signature(fn))
        except (TypeError, ValueError):
            sig = "(...)"
        out.append({"name": fn.__name__, "signature": sig,
                    "description": (fn.__doc__ or "").strip().splitlines()[0]})
    return out


if __name__ == "__main__":
    print("db.py — data-access tools for the hospital voice agent\n")
    for tool in list_tools():
        print(f"  {tool['name']}{tool['signature']}")
        print(f"      {tool['description']}\n")
