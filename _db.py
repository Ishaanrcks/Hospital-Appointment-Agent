"""Shared SQLite connection helpers for the hospital voice-agent database.

One place for: where the database file lives, and the per-connection PRAGMAs
that every caller must apply. Used by init_db.py, load_seed_file.py, and (from
Phase 2 on) db.py.

Thread-safety note: sqlite3 connections must NOT be shared across threads.
Every helper here returns a BRAND NEW connection; callers open one per thread
(or per query) and close it when done. See db.py for the writer-thread model
used by the live call path.
"""
import os
import sqlite3

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(_HERE, "hospital.db")
SCHEMA_PATH = os.path.join(_HERE, "data", "schema.sql")


def get_db_path():
    """Return the database file path (env HOSPITAL_DB_PATH, else ./hospital.db)."""
    return os.environ.get("HOSPITAL_DB_PATH", DEFAULT_DB_PATH)


def _dict_factory(cursor, row):
    """Row factory: yield plain dicts, never sqlite3.Row (LangGraph-ready)."""
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def connect(path=None, *, row_dicts=True, timeout=5.0, isolation_level=""):
    """Open a new SQLite connection with the project's standard PRAGMAs.

    foreign_keys and busy_timeout are per-connection and MUST be set every
    time. journal_mode (WAL) is a persistent property of the file itself and
    is set once by enable_wal() / init_db.py.

    isolation_level defaults to "" (the sqlite3 module manages transactions).
    The background writer in db.py passes isolation_level=None so it can drive
    BEGIN IMMEDIATE / COMMIT / ROLLBACK itself.
    """
    conn = sqlite3.connect(path or get_db_path(), timeout=timeout,
                           isolation_level=isolation_level)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if row_dicts:
        conn.row_factory = _dict_factory
    return conn


def enable_wal(conn):
    """Switch the database file to WAL mode (persists on the file)."""
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")


def table_names(conn):
    """Real user tables only — excludes sqlite_* and FTS shadow tables."""
    cur = conn.cursor()
    cur.row_factory = None
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%\\_fts%' ESCAPE '\\' "
        "ORDER BY name"
    )
    return [r[0] for r in cur.fetchall()]
