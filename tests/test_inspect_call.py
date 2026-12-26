"""test_inspect_call.py - Feature 7: the inspector shows turns in order with the
interrupted flag, TTFB, tool calls and emergencies, and is strictly read-only."""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED  # noqa: E402

_tmp = make_temp_db()
import _db  # noqa: E402
import db  # noqa: E402
import inspect_call  # noqa: E402


def counts():
    c = _db.connect(row_dicts=False)
    r = [c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
         for t in ("call_logs", "call_turns", "call_tool_calls", "emergency_cases")]
    c.close()
    return r


def test_report():
    cid = "insp-1"
    db.start_call(call_id=cid)
    db.log_turn(cid, "agent", "Hi, thanks for calling City Hospital.", intent="greeting")
    db.log_turn(cid, "caller", "I want to book Dr. Mehta", intent="schedule")
    db.log_turn(cid, "agent", "One moment.", intent="filler", latency_ms=420)
    db.log_tool_call(cid, "find_open_slots", "{}", "{}", success=True, duration_ms=35)
    db.log_turn(cid, "agent", "Dr. Mehta has Thursday at two thirty, and Friday at ten, and also Monday", intent="schedule",
                was_interrupted=True, latency_ms=420)
    db.log_turn(cid, "caller", "Thursday works", intent="schedule", was_interrupted=True)
    db.log_turn(cid, "agent", "Great, Thursday at two thirty.", intent="schedule", latency_ms=910)
    db.log_emergency_case(cid, 2, trigger_keyword="severe pain", transcript_excerpt="x", action_advised="go to ER")
    db.log_tool_call(cid, "book_appointment", "{}", "{}", success=False, duration_ms=12)
    db.shutdown()
    before = counts()
    rep = inspect_call.build_report(cid)
    after = counts()
    check("report produced", isinstance(rep, str) and cid in rep)
    check("READ-ONLY: row counts unchanged by running the inspector", before == after, (before, after))
    idx = [rep.index(s) for s in ("thanks for calling", "I want to book", "One moment.", "Monday", "Thursday works", "Great, Thursday")]
    check("turns appear in conversation order", idx == sorted(idx), idx)
    check("interrupted agent turn is flagged", "INTERRUPTED" in rep)
    check("only the interrupted turn is flagged as interrupted",
          rep.count("[INTERRUPTED") == 1, rep.count("[INTERRUPTED"))
    check("shows the caller turn that cut it off", 'cut off by caller turn #' in rep and "Thursday works" in rep)
    check("TTFB shown per agent turn", "TTFB 420 ms" in rep and "TTFB 910 ms" in rep)
    check("summary: 1 interrupted, max TTFB 910", "interrupted_agent_turns=1" in rep and "max=910" in rep, rep[-300:])
    check("tool calls listed, failure marked", "find_open_slots [ok" in rep and "book_appointment [FAILED" in rep)
    check("emergency listed", "EMERGENCY level 2" in rep and "severe pain" in rep)
    check("greeting/filler labelled as spoken-but-not-an-answer", "[greeting]" in rep and "[spoken filler]" in rep)


def test_missing_call_and_cli():
    check("unknown call -> None", inspect_call.build_report("nope") is None)
    check("CLI exit code 1 for unknown call", inspect_call.main(["nope"]) == 1)
    check("CLI exit code 0 for a real call", inspect_call.main(["insp-1"]) == 0)


def test_source_has_no_write_statements():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "inspect_call.py")).read()
    code = re.sub(r'""".*?"""', "", src, flags=re.S)
    check("inspector source contains no INSERT/UPDATE/DELETE/DROP/ALTER",
          not re.search(r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|DROP\s+\w+|ALTER\s+TABLE|REPLACE\s+INTO)\b", code, re.I))


if __name__ == "__main__":
    print("=" * 50); print("test_inspect_call.py"); print("=" * 50)
    test_report()
    test_missing_call_and_cli()
    test_source_has_no_write_statements()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_inspect_call PASSED"))
    sys.exit(1 if FAILED else 0)
