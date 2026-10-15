#!/usr/bin/env python3
"""Build (or safely re-build) the hospital SQLite database from schema.sql.

Idempotent: every object in schema.sql is "CREATE ... IF NOT EXISTS", so
running this repeatedly never drops data and never duplicates anything.
Leaves EVERY TABLE EMPTY — seed data is loaded separately with
load_seed_file.py.

Usage:
    python init_db.py            # create/upgrade ./hospital.db (or $HOSPITAL_DB_PATH)
    python init_db.py --reset    # delete the db file first (DESTROYS all data)
"""
import argparse
import os
import sys

import _db


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Create the empty hospital database from schema.sql.")
    parser.add_argument("--reset", action="store_true",
                        help="delete the database file first (DESTROYS all data)")
    args = parser.parse_args(argv)

    db_path = _db.get_db_path()
    print(f"Using database: {db_path}")

    if args.reset:
        removed_any = False
        for suffix in ("", "-wal", "-shm"):
            p = db_path + suffix
            if os.path.exists(p):
                os.remove(p)
                print(f"  removed {p}")
                removed_any = True
        if not removed_any:
            print("  (nothing to remove)")

    if not os.path.exists(_db.SCHEMA_PATH):
        sys.exit(f"ERROR: schema file not found: {_db.SCHEMA_PATH}")

    with open(_db.SCHEMA_PATH, "r", encoding="utf-8") as fh:
        schema_sql = fh.read()

    conn = _db.connect(db_path, row_dicts=False)
    try:
        _db.enable_wal(conn)
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        fk_on = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        print(f"journal_mode = {journal}")
        print(f"foreign_keys = {'ON' if fk_on else 'OFF'}")

        print("Applying schema.sql ...")
        conn.executescript(schema_sql)
        conn.commit()
        _migrate(conn)
        conn.commit()

        tables = _db.table_names(conn)
        views = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='view' ORDER BY name").fetchall()]
        triggers = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall()]
        fts_ok = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE name = 'call_turns_fts'"
        ).fetchone()[0] == 1

        # prove the FTS wiring works end to end (insert -> match -> cleanup),
        # all inside a rolled-back transaction so the db stays empty.
        fts_selftest = _fts_selftest(conn)

        print(f"  tables   : {len(tables)}")
        print(f"  views    : {len(views)}")
        print(f"  triggers : {len(triggers)}")
        print(f"  fts      : call_turns_fts  {'OK' if fts_ok else 'MISSING'}  "
              f"(sync self-test: {'OK' if fts_selftest else 'FAILED'})")

        print("Row counts (all must be 0):")
        total = 0
        for t in tables:
            n = conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            total += n
            print(f"  {t:<26} {n}")

        print(f"Database ready. {total} rows total. Safe to re-run.")
        if total != 0:
            print("NOTE: database is not empty — expected when re-running over "
                  "already-seeded data.")
        if not (fts_ok and fts_selftest and len(tables) == 29 and len(views) == 9):
            sys.exit("ERROR: schema did not build as expected (see counts above).")
    finally:
        conn.close()


def _migrate(conn):
    """Idempotent in-place upgrades for databases created by an older schema.
    Adds columns that CREATE TABLE IF NOT EXISTS cannot add to an existing table."""
    add = {
        "appointments": [("confirmation_sent_at", "TEXT")],
    }
    for table, cols in add.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in cols:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                print(f"  migrated: {table}.{name} added")


def _fts_selftest(conn):
    """Insert a throwaway call + turn, confirm the FTS trigger indexed it,
    then ROLL BACK so nothing is persisted."""
    try:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO call_logs (call_id) VALUES ('__selftest__')")
        conn.execute(
            "INSERT INTO call_turns (call_id, turn_index, speaker, transcript) "
            "VALUES ('__selftest__', 0, 'caller', 'the penguin waddled north')")
        hit = conn.execute(
            "SELECT count(*) FROM call_turns_fts WHERE call_turns_fts MATCH 'penguin'"
        ).fetchone()[0]
        return hit == 1
    except Exception as exc:  # pragma: no cover - diagnostic only
        print(f"  fts self-test error: {exc}")
        return False
    finally:
        conn.execute("ROLLBACK")


if __name__ == "__main__":
    main()
