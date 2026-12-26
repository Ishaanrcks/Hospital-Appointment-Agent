"""test_escalation.py — human-escalation, insurance summary, department lookup.

Self-contained: seeds departments, insurance providers/policies, a patient and
a call, then exercises escalate_to_human / get_insurance_summary /
get_department_info directly against a temp DB.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED

_tmp = make_temp_db()
import _db  # noqa: E402
import db   # noqa: E402


def _seed():
    c = _db.connect(row_dicts=False)
    c.executescript("""
        INSERT INTO departments (department_id, name, floor, phone_extension)
            VALUES (1, 'Billing', '1', '204');
        INSERT INTO departments (department_id, name, floor, phone_extension)
            VALUES (2, 'Cardiology', '3', '312');
        INSERT INTO departments (department_id, name, floor, phone_extension)
            VALUES (3, 'Cardiac ICU', '3', '313');

        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth)
            VALUES (1, '004829', 'Rahul Sharma', '1990-08-15');

        INSERT INTO insurance_providers (provider_id, name, phone)
            VALUES (1, 'Acme Health', '1-800-555-0100');

        -- active policy (no end date)
        INSERT INTO patient_insurance
            (patient_id, provider_id, member_id, plan_name, coverage_start, is_primary)
            VALUES (1, 1, 'MEM-001', 'Gold PPO', '2020-01-01', 1);
        -- expired policy
        INSERT INTO patient_insurance
            (patient_id, provider_id, member_id, plan_name, coverage_start,
             coverage_end, is_primary)
            VALUES (1, 1, 'MEM-000', 'Old Plan', '2010-01-01', '2015-01-01', 0);

        INSERT INTO call_logs (call_id) VALUES ('call-esc-1');
    """)
    c.commit()
    c.close()


def test_department_lookup_exact_ish():
    r = db.get_department_info(name="billing")
    check("department found by partial name", r["ok"] and len(r["departments"]) == 1
          and r["departments"][0]["phone_extension"] == "204", r)


def test_department_lookup_ambiguous_via_escalation():
    # "cardi" matches both Cardiology and Cardiac ICU
    r = db.escalate_to_human("call-esc-1", reason="wants cardiology",
                             department_name="cardi")
    check("ambiguous department still logs the escalation", r["ok"] and r.get("escalation_id"), r)
    check("ambiguous department reported, not guessed",
          (r.get("department_lookup_error") or {}).get("error") == "ambiguous_department"
          and r.get("department") is None, r)


def test_department_lookup_all():
    r = db.get_department_info()
    check("blank name lists all departments", r["ok"] and len(r["departments"]) == 3, r)


def test_escalate_with_resolved_department():
    r = db.escalate_to_human("call-esc-1", reason="billing dispute, caller frustrated",
                             department_name="billing", patient_id=1)
    check("escalation with resolved department succeeds",
          r["ok"] and r["department"] and r["department"]["phone_extension"] == "204", r)
    c = _db.connect(row_dicts=True)
    row = c.execute("SELECT patient_id, department_id, status FROM escalations "
                    "WHERE escalation_id = ?", (r["escalation_id"],)).fetchone()
    c.close()
    check("escalation row recorded with patient + department + pending status",
          row["patient_id"] == 1 and row["department_id"] == 1 and row["status"] == "pending",
          dict(row) if row else None)


def test_escalate_unknown_department_does_not_crash():
    r = db.escalate_to_human("call-esc-1", reason="wants to speak to someone",
                             department_name="Not A Real Dept")
    check("unknown department doesn't fail the escalation",
          r["ok"] and r["department"] is None
          and (r.get("department_lookup_error") or {}).get("error") == "department_not_found", r)


def test_escalate_no_department_named():
    r = db.escalate_to_human("call-esc-1", reason="just wants a human")
    check("escalation with no department named still logs cleanly",
          r["ok"] and r["department"] is None and r.get("department_lookup_error") is None, r)


def test_escalate_missing_call_row_does_not_lose_record():
    r = db.escalate_to_human("no-such-call", reason="orphan call_id")
    check("escalation for an unknown call_id still succeeds (call_id nulled, not dropped)",
          r["ok"] and r.get("escalation_id"), r)


def test_escalate_unverified_caller_no_patient_id():
    r = db.escalate_to_human("call-esc-1", reason="angry unverified caller")
    check("escalation works with no patient_id at all", r["ok"], r)


def test_insurance_summary():
    r = db.get_insurance_summary(1)
    check("insurance summary returns both policies", r["ok"] and len(r["policies"]) == 2, r)
    active = {p["member_id"]: p["active"] for p in r["policies"]}
    check("current policy marked active", active.get("MEM-001") == 1, active)
    check("expired policy marked inactive", active.get("MEM-000") == 0, active)


def test_insurance_summary_no_patient_id():
    r = db.get_insurance_summary(0)
    check("insurance summary requires a patient_id", r["ok"] is False, r)


def test_insurance_summary_no_policies():
    c = _db.connect(row_dicts=False)
    c.execute("INSERT INTO patients (patient_id, mrn, full_name, date_of_birth) "
              "VALUES (2, '004830', 'No Insurance Guy', '1985-05-05')")
    c.commit()
    c.close()
    r = db.get_insurance_summary(2)
    check("patient with no policies gets an empty (not error) result",
          r["ok"] and r["policies"] == [] and r["has_insurance_on_file"] is False, r)


if __name__ == "__main__":
    print("=" * 50)
    print("test_escalation.py")
    print("=" * 50)
    _seed()
    test_department_lookup_exact_ish()
    test_department_lookup_ambiguous_via_escalation()
    test_department_lookup_all()
    test_escalate_with_resolved_department()
    test_escalate_unknown_department_does_not_crash()
    test_escalate_no_department_named()
    test_escalate_missing_call_row_does_not_lose_record()
    test_escalate_unverified_caller_no_patient_id()
    test_insurance_summary()
    test_insurance_summary_no_patient_id()
    test_insurance_summary_no_policies()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_escalation PASSED"))
    sys.exit(1 if FAILED else 0)
