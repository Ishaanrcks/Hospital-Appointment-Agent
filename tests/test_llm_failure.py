"""test_llm_failure.py - FIX 5: on an LLM/graph failure the agent must NOT
re-speak its previous answer.

Runs the REAL compiled LangGraph with a fake agent LLM. Proves:
  * when the graph raises mid-turn AND produced no new assistant text, the
    result is failed=True with EMPTY text (never the prior turn's reply), so
    agent.py's apology path runs instead of replaying the last answer.
  * a normal "model said nothing but didn't error" turn is NOT a failure.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED  # noqa: E402

_tmp = make_temp_db()
import graph  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from test_fakes import ScriptedChat, ScriptedScope, run_turn  # noqa: E402


def _always_hospital(_text):
    return "HOSPITAL"


# A non-empty prior history whose last assistant turn is a real answer the
# agent must NOT repeat if this turn fails.
PRIOR_ANSWER = "The clinic opens at nine in the morning."
HISTORY = [
    HumanMessage(content="what time do you open?"),
    AIMessage(content=PRIOR_ANSWER),
]


def test_graph_exception_is_a_failure_not_a_replay():
    # Empty script -> ScriptedChat RAISES the moment the agent node calls it,
    # simulating an LLM API outage mid-turn.
    agent = ScriptedChat(script=[])
    graph.compile(llm=agent, tools=[], scope_llm=ScriptedScope(_always_hospital))
    res, _h = run_turn(graph, HISTORY, "and on Sundays?", call_id="f1")
    check("graph exception -> failed=True", res["failed"] is True, res)
    check("graph exception -> empty text (no new answer)", res["text"] == "", repr(res["text"]))
    check("graph exception -> the PREVIOUS answer is NOT reused",
          PRIOR_ANSWER not in res["text"], repr(res["text"]))


def test_model_said_nothing_is_not_a_failure():
    # Model returns successfully but with empty content: NOT a failure, so the
    # call must not be torn down by the apology path.
    agent = ScriptedChat(script=[AIMessage(content="")])
    graph.compile(llm=agent, tools=[], scope_llm=ScriptedScope(_always_hospital))
    res, _h = run_turn(graph, HISTORY, "mhm", call_id="f2")
    check("empty-but-no-error turn -> failed=False", res["failed"] is False, res)
    check("empty-but-no-error turn -> still no reused prior answer",
          PRIOR_ANSWER not in res["text"], repr(res["text"]))


if __name__ == "__main__":
    print("=" * 50)
    print("test_llm_failure.py")
    print("=" * 50)
    test_graph_exception_is_a_failure_not_a_replay()
    test_model_said_nothing_is_not_a_failure()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_llm_failure PASSED"))
    sys.exit(1 if FAILED else 0)
