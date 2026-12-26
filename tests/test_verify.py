"""Identity verification tests.

Self-seeds a temporary SQLite database (pointing HOSPITAL_DB_PATH at a temp
file, so the real ./hospital.db is never touched or required), inserts the
same patients the old in-memory mock held, runs the original assertions, then
cleans up. Safe to run with no seed data present.
"""
import os
import shutil
import sys
import tempfile

# Point the database at a throwaway temp file BEFORE importing mock_db.
_tmpdir = tempfile.mkdtemp(prefix="hospital_test_")
os.environ["HOSPITAL_DB_PATH"] = os.path.join(_tmpdir, "test.db")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _db  # noqa: E402
import db   # noqa: E402

# Build the schema and insert the fixtures the old PATIENTS dict held.
conn = _db.connect(row_dicts=False)
with open(_db.SCHEMA_PATH, "r", encoding="utf-8") as fh:
    conn.executescript(fh.read())
conn.executescript("""
    INSERT INTO patients (patient_id, mrn, full_name, date_of_birth) VALUES
        (1, '004829', 'Rahul Sharma', '1990-08-15'),
        (2, '005731', 'Priya Patel',  '1985-03-22'),
        (3, '006842', 'Amit Singh',   '1978-11-07'),
        (4, '007953', 'Sneha Mehta',  '1995-06-30');
""")
conn.commit()
conn.close()

from mock_db import verify_patient  # noqa: E402

tests = [
    ("Rahul Sharma", "15/08/1990", True),
    ("Priya Patel",  "22/03/1985", True),
    ("Wrong Name",   "15/08/1990", False),
    ("Rahul Sharma", "01/01/2000", False),
    # Identity must be EXACT, not a substring: a partial name must NOT verify
    # even with the correct DOB (prevents "John" matching "Johnson").
    ("Rahul",        "15/08/1990", False),
    ("Sharma",       "15/08/1990", False),
    # Case / surrounding + internal whitespace are normalised, so the exact
    # full name still verifies.
    ("  rahul   SHARMA ", "15/08/1990", True),
]

print("=" * 50)
print("PATIENT VERIFICATION TESTS")
print("=" * 50)
all_passed = True
for name, dob, should_pass in tests:
    pid, data = verify_patient(name, dob)
    passed = (data is not None) == should_pass
    all_passed = all_passed and passed
    status = "✅ PASS" if passed else "❌ FAIL"
    print(f"\n{status}")
    print(f"  Name: {name}, DOB: {dob}")
    print(f"  Result: {'Verified' if data else 'Denied'}")
    if data:
        print(f"  patient_id: {data.get('patient_id')}")

# Clean up the temporary database and directory.
db.shutdown()
shutil.rmtree(_tmpdir, ignore_errors=True)

print("\n" + "=" * 50)
print("All passed!" if all_passed else "Some failed — review above.")
print("=" * 50)
sys.exit(0 if all_passed else 1)
