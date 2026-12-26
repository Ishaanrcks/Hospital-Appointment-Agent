"""test_db.py — the schema creates correctly and foreign keys are enforced.

Self-contained: builds a fresh temp database, inserts only what it needs to
exercise FK violations, asserts the schema shape, then cleans up.
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED

_tmp = make_temp_db()
import _db  # noqa: E402


def test_schema_creates():
    c = _db.connect(row_dicts=False)
    tables = _db.table_names(c)
    views = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='view'").fetchall()]
    triggers = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()]
    fts = c.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name='call_turns_fts'").fetchone()[0]
    c.close()
    check("29 tables created", len(tables) == 29, f"{len(tables)} tables")
    check("9 views created", len(views) == 9, f"{len(views)} views")
    check("FTS virtual table present", fts == 1)
    check("profile-history trigger present", "trg_patient_profile_history" in triggers)


def test_foreign_keys_enforced():
    c = _db.connect(row_dicts=False)
    # valid parents for the appointments test
    c.execute("INSERT INTO patients (patient_id, full_name, date_of_birth) "
              "VALUES (1, 'Test Patient', '1990-01-01')")
    c.execute("INSERT INTO doctors (doctor_id, full_name) VALUES (1, 'Dr. Test')")
    c.commit()

    try:
        c.execute("INSERT INTO patient_phones (patient_id, phone_number) "
                  "VALUES (999, '5550000')")
        phone_ok = False
    except sqlite3.IntegrityError:
        phone_ok = True
    c.rollback()
    check("dangling patient_phones.patient_id rejected", phone_ok)

    try:
        c.execute("INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time) "
                  "VALUES (1, 999, '2099-01-01', '09:00')")
        doc_ok = False
    except sqlite3.IntegrityError:
        doc_ok = True
    c.rollback()
    check("dangling appointments.doctor_id rejected", doc_ok)

    # partial unique index: at most one LIVE appointment per (doctor,date,time)
    c.execute("INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time) "
              "VALUES (1, 1, '2099-01-01', '09:00')")
    try:
        c.execute("INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time) "
                  "VALUES (1, 1, '2099-01-01', '09:00')")
        uniq_ok = False
    except sqlite3.IntegrityError:
        uniq_ok = True
    c.rollback()
    check("double-booking (doctor,date,time) rejected", uniq_ok)
    c.close()


def test_wal_enabled():
    c = _db.connect(row_dicts=False)
    mode = c.execute("PRAGMA journal_mode").fetchone()[0]
    c.close()
    check("journal_mode is WAL", str(mode).lower() == "wal", mode)


if __name__ == "__main__":
    print("=" * 50)
    print("test_db.py")
    print("=" * 50)
    test_schema_creates()
    test_foreign_keys_enforced()
    test_wal_enabled()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_db PASSED"))
    sys.exit(1 if FAILED else 0)
