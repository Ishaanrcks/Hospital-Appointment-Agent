"""test_memory.py — context builds, the rolling profile overwrites (not appends),
FTS search works, and stale facts are flagged rather than asserted.

Self-contained: seeds one patient with conditions/allergies/facts and past calls.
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
        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language)
            VALUES (1, '004829', 'Rahul Sharma', '1990-08-15', 'English');
        INSERT INTO conditions (patient_id, name, status, onset_date)
            VALUES (1, 'Type 2 Diabetes', 'active', '2020-01-01');
        INSERT INTO allergies (patient_id, substance, severity)
            VALUES (1, 'Penicillin', 'severe');
        -- one fresh, one stale (>6 months) non-clinical fact
        INSERT INTO patient_facts (patient_id, fact_text, fact_key, is_clinical, confirmed_by_staff, last_confirmed_at)
            VALUES (1, 'Pharmacy: Westside Rx', 'pharmacy', 0, 1, '2026-09-01');
        INSERT INTO patient_facts (patient_id, fact_text, fact_key, is_clinical, confirmed_by_staff, last_confirmed_at)
            VALUES (1, 'Prefers morning calls', 'timing', 0, 1, '2025-01-01');
    """)
    c.commit()
    c.close()


def test_context_builds():
    ctx = db.get_call_context(patient_id=1)
    check("context ok + verified", ctx["ok"] and ctx["verified"])
    check("patient name in context", "Rahul Sharma" in ctx["context_text"], ctx["context_text"])
    check("condition in context", "Type 2 Diabetes" in ctx["context_text"])
    check("allergy in context", "Penicillin" in ctx["context_text"])


def test_stale_fact_flagged_not_asserted():
    ctx = db.get_call_context(patient_id=1)
    check("fresh fact asserted (usable)", "Pharmacy: Westside Rx" in ctx["usable_facts"], ctx["usable_facts"])
    check("stale fact NOT asserted", "Prefers morning calls" not in ctx["usable_facts"])
    check("stale fact flagged for re-confirmation",
          any("Prefers morning calls" in f["fact_text"] for f in ctx["stale_facts"]), ctx["stale_facts"])


def test_profile_overwrites_not_appends():
    db.update_patient_profile("Prefers morning appointments.", patient_id=1, call_id=None)
    db.update_patient_profile("Prefers afternoon now. Asks for Dr. Patel.", patient_id=1, call_id=None)
    db.shutdown()
    c = _db.connect(row_dicts=True)
    cur = c.execute("SELECT profile_text, word_count FROM patient_profile WHERE patient_id=1").fetchone()
    hist = c.execute("SELECT COUNT(*) n FROM patient_profile_history WHERE patient_id=1").fetchone()["n"]
    c.close()
    check("profile overwritten (not appended)",
          cur["profile_text"] == "Prefers afternoon now. Asks for Dr. Patel.", cur)
    check("one prior version archived", hist == 1, hist)


def test_fts_search():
    r = db.start_call()
    cid = r["call_id"]
    db.set_call_patient(cid, 1)
    db.log_turn(cid, "caller", "I need to refill my metformin prescription", intent="refill")
    db.log_turn(cid, "agent", "Sure, I can help with that refill.", intent="refill")
    db.shutdown()
    hit = db.search_past_calls("refill metformin", patient_id=1)
    check("FTS finds the refill turn", hit["ok"] and hit["count"] >= 1, hit)
    miss = db.search_past_calls("refill", patient_id=999)
    check("FTS scoped to another patient -> 0", miss["ok"] and miss["count"] == 0, miss)
    junk = db.search_past_calls("!!! ??? ")
    check("FTS junk query safe", junk["ok"] and junk["count"] == 0, junk)


if __name__ == "__main__":
    print("=" * 50)
    print("test_memory.py")
    print("=" * 50)
    _seed()
    test_context_builds()
    test_stale_fact_flagged_not_asserted()
    test_profile_overwrites_not_appends()
    test_fts_search()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_memory PASSED"))
    sys.exit(1 if FAILED else 0)
