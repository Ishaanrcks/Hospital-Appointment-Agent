"""test_subflow_context.py — ISSUE 4: verify/intake sub-flow carry-over.

After a failed verification where the caller stated a name, the context the LLM
receives must already contain that name (so it confirms rather than re-asking).
Pure logic — only langchain_core, no torch/audio.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import check, FAILED  # noqa: E402
from langchain_core.messages import HumanMessage  # noqa: E402
from subflow_context import carryover_note, carryover_messages  # noqa: E402


def test_note_contains_given_details():
    note = carryover_note(name="Rahul Sharma", dob="15 August 1990", outcome="failed")
    check("failed note mentions the name the caller gave", "Rahul Sharma" in note, note)
    check("failed note mentions the DOB", "15 August 1990" in note, note)
    check("failed note says it couldn't be matched", "could not match" in note.lower(), note)
    check("failed note asks to confirm, not re-ask", "confirm" in note.lower(), note)


def test_note_empty_when_nothing():
    check("no details → empty note", carryover_note(name=None, dob=None) == "")
    check("blank strings → empty note", carryover_note(name="  ", dob="") == "")


def test_name_only():
    note = carryover_note(name="Johnson", dob=None, outcome="failed")
    check("name-only note still carries the name", "Johnson" in note, note)
    check("name-only note omits DOB phrasing", "date of birth" not in note.lower(), note)


def test_carryover_messages_feed_the_llm():
    # The exact ISSUE-4 guarantee: the history fed to the LLM contains the name.
    msgs = carryover_messages(name="Rahul Sharma", dob="1990-08-15", outcome="failed")
    check("one carry-over message produced", len(msgs) == 1, msgs)
    check("it is a HumanMessage (safe _history_window boundary)", isinstance(msgs[0], HumanMessage))
    check("the LLM-visible content contains the caller's name", "Rahul Sharma" in msgs[0].content, msgs[0].content)
    check("nothing to carry → no messages", carryover_messages(name=None, dob=None) == [])


if __name__ == "__main__":
    print("=" * 50)
    print("test_subflow_context.py")
    print("=" * 50)
    test_note_contains_given_details()
    test_note_empty_when_nothing()
    test_name_only()
    test_carryover_messages_feed_the_llm()
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_subflow_context PASSED"))
    sys.exit(1 if FAILED else 0)
