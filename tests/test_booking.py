"""test_booking.py — double-booking is rejected, with no partial state.

Self-contained: seeds one patient, one doctor and a recurring weekly schedule,
then books and re-books the same (doctor, date, time) to prove the database
itself refuses the second booking.
"""
import datetime
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED

_tmp = make_temp_db()
import _db  # noqa: E402
import db   # noqa: E402

# a weekday that is definitely in the future within the next week, at 10:00
_D1 = (datetime.date.today() + datetime.timedelta(days=2))
_D2 = (datetime.date.today() + datetime.timedelta(days=3))
DATE1, DATE2 = _D1.isoformat(), _D2.isoformat()
WD1, WD2 = _D1.weekday(), _D2.weekday()


def _seed():
    c = _db.connect(row_dicts=False)
    c.executescript("""
        INSERT INTO departments (department_id, name) VALUES (1, 'Cardiology');
        INSERT INTO doctors (doctor_id, full_name, department_id) VALUES (1, 'Dr. Patel', 1);
        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth)
            VALUES (1, '004829', 'Rahul Sharma', '1990-08-15');
    """)
    for wd in {WD1, WD2}:
        for t in ('10:00', '11:00', '14:00'):
            c.execute("INSERT INTO doctor_schedules (doctor_id, weekday, slot_time) "
                      "VALUES (1, ?, ?)", (wd, t))
    c.commit()
    c.close()


def test_book_success():
    r = db.book_appointment(1, date=DATE1, time="10:00", doctor_name="Dr. Patel",
                            reason="follow-up")
    check("book_appointment succeeds", r["ok"] and r["doctor_name"] == "Dr. Patel", r)


def test_double_booking_rejected():
    db.book_appointment(1, date=DATE1, time="11:00", doctor_name="Dr. Patel")
    second = db.book_appointment(1, date=DATE1, time="11:00", doctor_name="Dr. Patel")
    check("second booking of same (doctor,date,time) -> slot_taken",
          second.get("error") == "slot_taken", second)
    c = _db.connect(row_dicts=True)
    n = c.execute("SELECT COUNT(*) n FROM appointments "
                  "WHERE doctor_id=1 AND appt_date=? AND appt_time='11:00' "
                  "AND status='booked'", (DATE1,)).fetchone()["n"]
    c.close()
    check("no partial state: exactly 1 live appointment", n == 1, n)


def test_not_in_schedule_rejected():
    r = db.book_appointment(1, date=DATE1, time="09:00", doctor_name="Dr. Patel")
    check("booking a time not in the doctor's schedule -> not_in_schedule",
          r.get("error") == "not_in_schedule", r)


def test_database_enforces_partial_unique():
    c = _db.connect(row_dicts=False)
    c.execute("INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time) "
              "VALUES (1, 1, ?, '14:00')", (DATE1,))
    try:
        c.execute("INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time) "
                  "VALUES (1, 1, ?, '14:00')", (DATE1,))
        ok = False
    except sqlite3.IntegrityError:
        ok = True
    c.rollback()
    # a CANCELLED row at that time must NOT block a fresh booking
    c.execute("INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time, status) "
              "VALUES (1, 1, ?, '14:00', 'cancelled')", (DATE1,))
    try:
        c.execute("INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time) "
                  "VALUES (1, 1, ?, '14:00')", (DATE1,))
        cancel_ok = True
    except sqlite3.IntegrityError:
        cancel_ok = False
    c.rollback()
    c.close()
    check("partial UNIQUE blocks two LIVE rows same (doctor,date,time)", ok)
    check("a cancelled row does NOT block re-booking that time", cancel_ok)


def test_reschedule():
    r = db.book_appointment(1, date=DATE1, time="10:00", doctor_name="Dr. Patel")
    aid = r["appointment_id"] if r.get("ok") else db.get_patient_appointments(1)["appointments"][0]["appointment_id"]
    res = db.reschedule_appointment(aid, new_date=DATE2, new_time="11:00")
    if WD2 in {WD1, WD2}:  # DATE2 has schedule rows too
        check("reschedule to a valid new time succeeds",
              res["ok"] and res["slot_date"] == DATE2 and res["slot_time"] == "11:00", res)
        c = _db.connect(row_dicts=True)
        row = c.execute("SELECT appt_date, appt_time FROM appointments WHERE appointment_id=?",
                        (aid,)).fetchone()
        c.close()
        check("appointment row moved", row["appt_date"] == DATE2 and row["appt_time"] == "11:00", dict(row))


def test_cancel_frees_time():
    r = db.book_appointment(1, date=DATE2, time="14:00", doctor_name="Dr. Patel")
    aid = r["appointment_id"]
    c = db.cancel_appointment(aid)
    check("cancel_appointment ok", c["ok"] and "available again" in c.get("note", ""), c)
    again = db.book_appointment(1, date=DATE2, time="14:00", doctor_name="Dr. Patel")
    check("that time can be re-booked after cancel", again.get("ok") is True, again)


def test_ownership_guard():
    # Patient 2 exists; the appointment below belongs to patient 1.
    c = _db.connect(row_dicts=False)
    c.execute("INSERT OR IGNORE INTO patients (patient_id, mrn, full_name, date_of_birth) "
              "VALUES (2, '009999', 'Priya Verma', '1985-02-20')")
    c.commit()
    c.close()
    r = db.book_appointment(1, date=DATE1, time="10:00", doctor_name="Dr. Patel")
    aid = r["appointment_id"] if r.get("ok") else db.get_patient_appointments(1)["appointments"][0]["appointment_id"]

    # A DIFFERENT patient (2) must not be able to cancel patient 1's appointment.
    bad = db.cancel_appointment(aid, patient_id=2)
    check("cancel by a different patient is refused (not_owner)",
          bad.get("ok") is False and bad.get("error") == "not_owner", bad)
    # Reschedule by a different patient is refused too.
    bad2 = db.reschedule_appointment(aid, new_date=DATE2, new_time="11:00", patient_id=2)
    check("reschedule by a different patient is refused (not_owner)",
          bad2.get("ok") is False and bad2.get("error") == "not_owner", bad2)
    # The record is untouched: still booked at its original date/time.
    c = _db.connect(row_dicts=True)
    row = c.execute("SELECT appt_date, appt_time, status FROM appointments WHERE appointment_id=?",
                    (aid,)).fetchone()
    c.close()
    check("the owner's appointment is unchanged after refused attempts",
          row["status"] == "booked" and row["appt_date"] == DATE1 and row["appt_time"] == "10:00", dict(row))
    # The real owner (patient 1) can still cancel it.
    good = db.cancel_appointment(aid, patient_id=1)
    check("the real owner can still cancel", good.get("ok") is True, good)


if __name__ == "__main__":
    print("=" * 50)
    print("test_booking.py")
    print("=" * 50)
    _seed()
    test_book_success()
    test_double_booking_rejected()
    test_not_in_schedule_rejected()
    test_database_enforces_partial_unique()
    test_reschedule()
    test_cancel_frees_time()
    test_ownership_guard()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_booking PASSED"))
    sys.exit(1 if FAILED else 0)
