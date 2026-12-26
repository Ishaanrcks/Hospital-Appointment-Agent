"""Shared, self-contained helpers for the test scripts.

No seed data lives here — each test inserts its own fixtures into a fresh
temporary database and cleans up after itself, so the tests pass even with an
empty (or nonexistent) ./hospital.db.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILED = []


def make_temp_db():
    """Point HOSPITAL_DB_PATH at a fresh temp file and build the schema."""
    tmp = tempfile.mkdtemp(prefix="hospital_test_")
    os.environ["HOSPITAL_DB_PATH"] = os.path.join(tmp, "test.db")
    import _db
    conn = _db.connect(row_dicts=False)
    _db.enable_wal(conn)   # mirror init_db.py so the temp DB is also WAL
    with open(_db.SCHEMA_PATH, "r", encoding="utf-8") as fh:
        conn.executescript(fh.read())
    conn.commit()
    conn.close()
    return tmp


def teardown(tmp):
    """Flush the db writer (if any) and remove the temp dir."""
    try:
        import db
        db.shutdown()
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)


def check(label, cond, detail=""):
    """Print a pass/fail line and record failures. Returns cond."""
    if cond:
        print(f"  [ok  ] {label}")
    else:
        print(f"  [FAIL] {label}" + (f"  -- {detail}" if detail else ""))
        FAILED.append(label)
    return cond
