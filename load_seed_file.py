#!/usr/bin/env python3
"""Load an external .sql file into the hospital database — all-or-nothing.

    python load_seed_file.py path/to/seed.sql

Behaviour:
  * the whole file is applied inside ONE transaction;
  * PRAGMA foreign_keys is ON, so an immediate FK violation aborts the load;
  * after applying, PRAGMA foreign_key_check runs as a final guard for any
    deferred/rowid dangling references;
  * the transaction is COMMITTED only if everything is clean, otherwise it is
    ROLLED BACK and nothing is left half-imported.

The seed file should contain plain data statements (INSERT ...). It must NOT
contain its own BEGIN / COMMIT / ROLLBACK — this script owns the transaction.
Run init_db.py first so the schema exists.
"""
import os
import sys

import _db


def load_seed_file(sql_path, db_path=None):
    """Apply sql_path to the database. Returns a result dict; never raises for
    an ordinary bad-seed-file situation."""
    db_path = db_path or _db.get_db_path()

    if not os.path.exists(sql_path):
        return {"ok": False, "error": f"seed file not found: {sql_path}"}
    if not os.path.exists(db_path):
        return {"ok": False,
                "error": f"database not found: {db_path} — run init_db.py first"}

    with open(sql_path, "r", encoding="utf-8") as fh:
        seed_sql = fh.read()

    lowered = seed_sql.lower()
    for banned in ("begin;", "begin transaction", "commit;", "commit transaction",
                   "rollback"):
        if banned in lowered:
            return {"ok": False,
                    "error": f"seed file contains its own transaction control "
                             f"('{banned.strip(';')}') — remove it; this loader "
                             f"owns the transaction"}

    conn = _db.connect(db_path, row_dicts=False)
    try:
        table_count_before = _row_total(conn)

        # executescript() commits any pending transaction first, then runs the
        # script, and does NOT issue an implicit COMMIT at the end. So we open
        # our own transaction by putting BEGIN at the top of the script text,
        # and it stays open for the foreign_key_check + explicit COMMIT/ROLLBACK.
        try:
            conn.executescript("BEGIN;\n" + seed_sql)
        except Exception as exc:
            _safe_rollback(conn)
            return {"ok": False, "error": f"SQL error while applying seed: {exc}"}

        bad_fks = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad_fks:
            _safe_rollback(conn)
            return {
                "ok": False,
                "error": "foreign key violations — seed NOT applied",
                "violations": [
                    {"table": r[0], "rowid": r[1], "parent": r[2], "fk_index": r[3]}
                    for r in bad_fks
                ],
            }

        conn.execute("COMMIT")
        rows_after = _row_by_table(conn)
        return {
            "ok": True,
            "db_path": db_path,
            "rows_added_total": _row_total(conn) - table_count_before,
            "row_counts": {t: n for t, n in rows_after.items() if n > 0},
        }
    finally:
        conn.close()


def _row_total(conn):
    return sum(_row_by_table(conn).values())


def _row_by_table(conn):
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in _db.table_names(conn)}


def _safe_rollback(conn):
    try:
        conn.execute("ROLLBACK")
    except Exception:
        pass


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        sys.exit("usage: python load_seed_file.py <path-to-seed.sql>")

    sql_path = argv[0]
    print(f"Loading {sql_path} into {_db.get_db_path()}")
    result = load_seed_file(sql_path)

    if not result["ok"]:
        print(f"  FAILED: {result['error']}")
        for v in result.get("violations", []):
            print(f"    {v['table']} rowid {v['rowid']} -> missing {v['parent']}")
        sys.exit(1)

    print(f"  COMMIT — {result['rows_added_total']} rows added")
    for table, n in sorted(result["row_counts"].items()):
        print(f"    {table:<26} {n}")
    print("Done.")


if __name__ == "__main__":
    main()
