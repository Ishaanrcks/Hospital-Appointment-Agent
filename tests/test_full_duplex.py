#!/usr/bin/env python3
"""test_full_duplex.py - Feature 5: reproducible full-duplex acceptance harness.

The Rime PS "full-duplex test example": inject a delay into a tool, interrupt
mid-work, change one part of the request, and verify
  (a) the in-flight work bails on the interrupt token,
  (b) the pre-change write NEVER commits, and stale results are never spoken,
  (c) the final answer reflects what the caller actually asked.
No microphone, no API keys: the real LangGraph + real SQLite, a rule-based fake LLM,
and a second thread that bumps the token exactly as agent.interrupt_rime() does.
Exits non-zero on any failure and prints the measured timings.

What this does NOT exercise: the sounddevice playback loop (play_interruptible's own
token check) - that needs audio hardware. The delay is test-only: DEMO_TOOL_DELAY_S,
off (0) in normal runs.
"""
import datetime
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED  # noqa: E402

_tmp = make_temp_db()
import _db  # noqa: E402
import db  # noqa: E402
import graph  # noqa: E402
import pending_actions as pa  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from pydantic import Field  # noqa: E402
from test_fakes import tool_call  # noqa: E402

DATE = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
DELAY_S = 2.0
BARGE_AT_S = 0.4


class RuleChat(BaseChatModel):
    """Answers by RULE (not by script position), so it behaves the same whether or
    not an interrupted turn's final call ever happened."""
    log: list = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "rule"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        last = messages[-1]
        if isinstance(last, ToolMessage):
            d = json.loads(last.content)
            if d.get("pending"):
                msg = AIMessage(content=f"Shall I {d['summary']}?")
            elif d.get("confirmed"):
                msg = AIMessage(content=f"Done - booked {d['doctor_name']} at {d['slot_time']}.")
            else:
                msg = AIMessage(content="STALE: sorry, that did not go through.")
        else:
            t = last.content.lower()
            if "yes" in t:
                msg = tool_call("confirm_pending_action")
            elif "3:30" in t:
                msg = tool_call("book_appointment", doctor_name="Dr. Mehta", date=DATE, time="15:30")
            else:
                msg = tool_call("book_appointment", doctor_name="Dr. Mehta", date=DATE, time="14:30")
        self.log.append(type(last).__name__)
        return ChatResult(generations=[ChatGeneration(message=msg)])


def seed():
    c = _db.connect(row_dicts=False)
    c.executescript("""
        INSERT INTO departments (department_id, name) VALUES (1, 'Cardiology');
        INSERT INTO doctors (doctor_id, full_name, department_id) VALUES (1, 'Dr. Mehta', 1);
        INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, email)
            VALUES (1, '004829', 'Rahul Sharma', '1990-08-15', NULL);
    """)
    wd = datetime.date.fromisoformat(DATE).weekday()
    for t in ("14:30", "15:30"):
        c.execute("INSERT INTO doctor_schedules (doctor_id, weekday, slot_time) VALUES (1, ?, ?)", (wd, t))
    c.commit(); c.close()
    db.start_call(call_id="fd")


def appts():
    c = _db.connect(row_dicts=True)
    r = c.execute("SELECT appt_time FROM appointments WHERE status='booked' AND patient_id=1").fetchall()
    c.close()
    return sorted(x["appt_time"] for x in r)


class Caller:
    """Drives turns the way agent.py does: one token per turn, history carried over,
    and a speak() spy that applies the SAME stale-result rule as _on_segment_impl."""

    def __init__(self):
        self.token = [0]
        self.history = []
        self.spoken = []
        graph.set_token_getter(lambda: self.token[0])
        graph.compile(llm=RuleChat(), tools=graph.build_tools())

    def turn(self, text):
        my = self.token[0]                                 # captured at segment start
        state = {"messages": list(self.history) + [HumanMessage(content=text)], "call_id": "fd",
                 "patient_id": 1, "verified": True, "active_intent": "general", "context_block": ""}
        res = graph.run_agent(state, my, lambda: self.token[0])
        return my, res

    def maybe_speak(self, my, res):
        """mirror of get_llm_response + _on_segment_impl's stale discards"""
        if res.get("interrupted") or self.token[0] != my:
            return False
        self.history = list(res["messages"])
        self.spoken.append(res["text"])
        return True


def main():
    seed()
    c = Caller()
    print("Full-duplex acceptance scenario (delay %.1fs inside the write step)\n" % DELAY_S)

    # control: with the flag OFF the write is immediate (delay is test-only)
    os.environ.pop("DEMO_TOOL_DELAY_S", None)
    os.environ.pop("DEMO_MODE", None)
    check("control: delay flag is OFF by default", graph._demo_tool_delay_s() == 0.0)

    # turn A: propose 2:30 (no delay on a proposal)
    my, res = c.turn("book Dr. Mehta Thursday at 2:30")
    c.maybe_speak(my, res)
    check("A: proposal spoken, nothing written yet", appts() == [] and "Shall I" in c.spoken[-1], (appts(), c.spoken))

    # turn B: "yes" -> slow write step; caller barges in mid-work
    os.environ["DEMO_TOOL_DELAY_S"] = str(DELAY_S)
    box = {}
    t_start = time.time()

    def run_b():
        box["my"], box["res"] = c.turn("yes")
        box["t_end"] = time.time()
    th = threading.Thread(target=run_b)
    th.start()
    time.sleep(BARGE_AT_S)
    t_bump = time.time()
    c.token[0] += 1                                        # exactly what interrupt_rime() does
    th.join(timeout=10)
    bail_ms = (box["t_end"] - t_bump) * 1000
    total_s = box["t_end"] - t_start
    print(f"  timings: barge-in at +{BARGE_AT_S*1000:.0f} ms; run_agent returned {bail_ms:.0f} ms later "
          f"({total_s:.2f}s total vs the {DELAY_S:.1f}s the write would have taken)")
    spoke_b = c.maybe_speak(box["my"], box["res"])

    check("(a) in-flight turn bailed on the token (reported interrupted)", box["res"].get("interrupted") is True, box["res"].get("interrupted"))
    check(f"(a) it bailed promptly ({bail_ms:.0f} ms after the barge-in, not after the full delay)", bail_ms < 800 and total_s < DELAY_S, (bail_ms, total_s))
    check("(b) the pre-change write NEVER committed", appts() == [], appts())
    check("(b) the stale answer was never spoken", spoke_b is False and not any("STALE" in s or "booked" in s.lower() for s in c.spoken), c.spoken)

    # turn C: the changed request (token already bumped, so my_token is the new one)
    os.environ["DEMO_TOOL_DELAY_S"] = "0"
    my, res = c.turn("actually make it 3:30")
    ok = c.maybe_speak(my, res)
    check("C: corrected proposal spoken", ok and "3:30 PM" in c.spoken[-1], c.spoken)
    check("C: the earlier 2:30 proposal was superseded, still nothing written", appts() == [] and pa.get("fd")["params"]["time"] == "15:30", pa.get("fd"))

    # turn D: "yes" - this time nobody interrupts
    my, res = c.turn("yes")
    ok = c.maybe_speak(my, res)
    check("(c) final answer reflects the CHANGED request (3:30, not 2:30)", ok and "15:30" in c.spoken[-1] and "14:30" not in c.spoken[-1], c.spoken)
    check("(c) the database holds exactly the changed booking, none for the old time", appts() == ["15:30"], appts())
    check("no spoken line ever mentioned the abandoned 2:30 booking as done", not any("14:30" in s for s in c.spoken), c.spoken)

    graph.set_token_getter(None)
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_full_duplex PASSED"))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
