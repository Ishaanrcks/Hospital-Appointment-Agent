"""test_call_log.py — a call can be replayed turn by turn.

Self-contained: starts a call, logs alternating caller/agent turns with intent,
interruption and latency, ends the call, then reads the turns back in order and
reconstructs the conversation.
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
    c.execute("INSERT INTO patients (patient_id, mrn, full_name, date_of_birth) "
              "VALUES (1, '004829', 'Rahul Sharma', '1990-08-15')")
    c.commit()
    c.close()


def test_replay_turn_by_turn():
    r = db.start_call()
    cid = r["call_id"]
    db.set_call_patient(cid, 1)

    script = [
        ("caller", "I want to book an appointment with Dr Patel", "schedule", False, None),
        ("agent",  "Dr Patel has an opening tomorrow at nine.",  "schedule", False, 2140),
        ("caller", "yes book it",                                "booking",  True,  None),
        ("agent",  "Confirmed, your appointment is booked.",     "booking",  False, 1730),
    ]
    for speaker, text, intent, interrupted, latency in script:
        db.log_turn(cid, speaker, text, intent=intent,
                    was_interrupted=interrupted, latency_ms=latency)
    db.log_tool_call(cid, "book_appointment",
                     '{"patient_id":1,"doctor_name":"Dr Patel","date":"2099-01-05","time":"09:00"}',
                     '{"ok":true}', success=True, duration_ms=24)

    end = db.end_call(cid, "caller_hung_up")
    check("end_call records duration + turn count",
          end["ok"] and end["turn_count"] == 4 and end["duration_s"] is not None, end)

    db.shutdown()
    c = _db.connect(row_dicts=True)
    turns = c.execute(
        "SELECT turn_index, speaker, transcript, intent, was_interrupted, latency_ms "
        "FROM call_turns WHERE call_id = ? ORDER BY turn_index", (cid,)).fetchall()
    tool = c.execute(
        "SELECT tool_name, success FROM call_tool_calls WHERE call_id = ?", (cid,)).fetchone()
    log = c.execute(
        "SELECT started_at, ended_at, end_reason, turn_count, patient_id "
        "FROM call_logs WHERE call_id = ?", (cid,)).fetchone()
    c.close()

    check("4 turns recorded in order 0..3",
          [t["turn_index"] for t in turns] == [0, 1, 2, 3], turns)
    check("speakers alternate caller/agent",
          [t["speaker"] for t in turns] == ["caller", "agent", "caller", "agent"])
    check("intent captured", turns[0]["intent"] == "schedule" and turns[2]["intent"] == "booking",
          [t["intent"] for t in turns])
    check("barge-in flag captured on caller turn", turns[2]["was_interrupted"] == 1)
    check("latency captured on agent turn", turns[1]["latency_ms"] == 2140, turns[1])
    check("tool call recorded", tool and tool["tool_name"] == "book_appointment" and tool["success"] == 1, tool)
    check("call_logs finalized", log["ended_at"] and log["end_reason"] == "caller_hung_up"
          and log["turn_count"] == 4 and log["patient_id"] == 1, log)

    # Replay: reconstruct the conversation text from the turns, in order.
    replay = "\n".join(f"{t['speaker']}: {t['transcript']}" for t in turns)
    check("replay reconstructs the conversation",
          replay.startswith("caller: I want to book") and "agent: Confirmed" in replay, replay)


if __name__ == "__main__":
    print("=" * 50)
    print("test_call_log.py")
    print("=" * 50)
    _seed()
    test_replay_turn_by_turn()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_call_log PASSED"))
    sys.exit(1 if FAILED else 0)
