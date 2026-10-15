#!/usr/bin/env python3
"""inspect_call.py <call_id> - what the caller actually heard (Feature 7).

Rebuilds one call from the DATABASE ONLY (call_logs, call_turns, call_tool_calls,
emergency_cases) - never from the demo frontend - so it keeps working when the
transport changes. READ-ONLY: it only ever runs SELECT.

How to read it
  * Agent lines flagged INTERRUPTED were generated in full but only partly heard:
    the caller barged in. The database stores a boolean, not how far playback got,
    so the report shows the full generated text and the caller turn that cut it off;
    it cannot say "heard 40%".
  * Tool calls and emergencies are placed by timestamp. Timestamps have 1-second
    resolution, so inside one second a tool/emergency is placed just before the next agent reply.
  * Fillers / greeting / prompts appear as agent turns only if agent.py logged them
    (it does, with intent filler / greeting / silence_prompt / wrapup_warning).

Usage:  python inspect_call.py <call_id>      (HOSPITAL_DB_PATH honoured)
        python inspect_call.py --latest
"""
import os
import sys

from dotenv import load_dotenv
load_dotenv()   # honour HOSPITAL_DB_PATH (and any other vars) set in .env

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _db  # noqa: E402

_RANK = {"tool": 1, "emergency": 2}
_SPOKEN_ONLY = {"filler": "spoken filler", "greeting": "greeting", "silence_prompt": "silence prompt",
                "wrapup_warning": "wrap-up warning", "repeat": "replayed on request",
                "delivery": "delivery change ack"}


def _fetch(conn, call_id):
    call = conn.execute("SELECT * FROM call_logs WHERE call_id = ?", (call_id,)).fetchone()
    turns = conn.execute("SELECT * FROM call_turns WHERE call_id = ? ORDER BY turn_index", (call_id,)).fetchall()
    tools = conn.execute("SELECT * FROM call_tool_calls WHERE call_id = ? ORDER BY tool_call_id", (call_id,)).fetchall()
    emerg = conn.execute("SELECT * FROM emergency_cases WHERE call_id = ? ORDER BY case_id", (call_id,)).fetchall()
    patient = None
    if call and call.get("patient_id"):
        patient = conn.execute("SELECT full_name FROM patients WHERE patient_id = ?", (call["patient_id"],)).fetchone()
    return call, turns, tools, emerg, patient


def build_report(call_id, db_path=None):
    """Return the report text, or None if the call does not exist."""
    conn = _db.connect(db_path, row_dicts=True)
    try:
        call, turns, tools, emerg, patient = _fetch(conn, call_id)
    finally:
        conn.close()
    if not call:
        return None

    # Turns ALWAYS keep their turn_index order (timestamps are 1-second resolution, so
    # sorting turns by time would shuffle a fast conversation). Tool calls and
    # emergencies are inserted before the first AGENT turn logged at/after their
    # timestamp - a tool runs after the caller spoke and before the agent's reply is
    # logged. Within one second this is approximate (documented in the module doc).
    side = [(tc["called_at"], "tool", i, tc) for i, tc in enumerate(tools)]
    side += [(e["detected_at"], "emergency", i, e) for i, e in enumerate(emerg)]
    placed = {}
    for ts, kind, i, row in sorted(side, key=lambda x: (x[0] or "", _RANK[x[1]], x[2])):
        pos = len(turns)
        for k, t in enumerate(turns):
            if t["speaker"] == "agent" and (t["started_at"] or "") >= (ts or ""):
                pos = k
                break
        placed.setdefault(pos, []).append((ts, kind, i, row))
    events = []
    for k, t in enumerate(turns):
        for ts, kind, i, row in placed.get(k, []):
            events.append((ts, 0, i, kind, row))
        events.append((t["started_at"], 0, t["turn_index"], "turn", t))
    for ts, kind, i, row in placed.get(len(turns), []):
        events.append((ts, 0, i, kind, row))

    caller_turns = [t for t in turns if t["speaker"] == "caller"]
    out = []
    out.append("=" * 72)
    out.append(f"CALL {call['call_id']}")
    out.append(f"  patient : {patient['full_name'] if patient else '(not identified)'}"
               f"   verified: {'yes' if call.get('verified') else 'no'}")
    out.append(f"  started : {call['started_at']}   ended: {call.get('ended_at') or '(still open)'}"
               f"   end_reason: {call.get('end_reason') or '-'}")
    out.append("=" * 72)

    for _ts, _r, _i, kind, row in events:
        if kind == "turn":
            t = row
            who = t["speaker"].upper()
            tag = ""
            if t["speaker"] == "agent":
                label = _SPOKEN_ONLY.get(t.get("intent") or "")
                if t["was_interrupted"]:
                    tag = "  [INTERRUPTED - generated in full, only partly heard]"
                elif label:
                    tag = f"  [{label}]"
                if t.get("latency_ms"):
                    tag += f"  (TTFB {t['latency_ms']} ms)"
            elif t["was_interrupted"]:
                tag = "  [barged in over the agent]"
            out.append(f"{t['started_at']}  #{t['turn_index']:<3} {who:<6}{tag}")
            out.append(f"      {t['transcript']}")
            if t["speaker"] == "agent" and t["was_interrupted"]:
                nxt = next((c for c in caller_turns if c["turn_index"] > t["turn_index"]), None)
                out.append("      -> cut off by caller turn "
                           + (f"#{nxt['turn_index']}: \"{nxt['transcript']}\"" if nxt else "(none logged)"))
        elif kind == "tool":
            ok = "ok" if row["success"] else "FAILED"
            out.append(f"{row['called_at']}        TOOL   {row['tool_name']} [{ok}"
                       + (f", {row['duration_ms']} ms" if row.get("duration_ms") else "") + "]")
        else:
            out.append(f"{row['detected_at']}        EMERGENCY level {row['level']} "
                       f"(keyword: {row.get('trigger_keyword')}) -> advised: {row.get('action_advised')}")

    agent = [t for t in turns if t["speaker"] == "agent"]
    interrupted = [t for t in agent if t["was_interrupted"]]
    lats = [t["latency_ms"] for t in agent if t.get("latency_ms")]
    out.append("-" * 72)
    out.append(f"SUMMARY  turns={len(turns)}  agent_turns={len(agent)}  "
               f"interrupted_agent_turns={len(interrupted)}  tool_calls={len(tools)} "
               f"(failed {sum(1 for x in tools if not x['success'])})  emergencies={len(emerg)}")
    if lats:
        out.append(f"         TTFB ms: min={min(lats)}  mean={sum(lats)//len(lats)}  max={max(lats)}  (n={len(lats)})")
    else:
        out.append("         TTFB ms: none recorded")
    return "\n".join(out)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 2
    call_id = argv[0]
    if call_id == "--latest":
        conn = _db.connect(row_dicts=True)
        row = conn.execute("SELECT call_id FROM call_logs ORDER BY started_at DESC LIMIT 1").fetchone()
        conn.close()
        if not row:
            print("no calls recorded")
            return 1
        call_id = row["call_id"]
    rep = build_report(call_id)
    if rep is None:
        print(f"no such call: {call_id}")
        return 1
    print(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
