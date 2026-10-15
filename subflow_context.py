"""Carry verify/intake sub-flow answers into the LLM's context (ISSUE 4).

When the agent's verify/intake sub-flow collects details (name, DOB, …) but
then hands control to the LLM graph — most importantly when verification FAILS
and the caller is routed to registration — those caller turns were logged to
the DB but never added to `conversation_history`, so the LLM re-asked for a
name the caller had already given.

These helpers build a short, natural HumanMessage summarising what the caller
already provided, so the LLM confirms it rather than collecting it from
scratch. Kept dependency-light (only langchain_core) so it is unit-testable.
"""
from langchain_core.messages import HumanMessage


def carryover_note(name=None, dob=None, outcome="failed"):
    """Plain first-person text of what the caller already gave, phrased so the
    LLM will confirm rather than re-ask. Returns "" when nothing was collected.

    `outcome` is "failed" (automated verification didn't match) or "collected"
    (sub-flow just gathered the details).
    """
    parts = []
    if name and str(name).strip():
        parts.append(f"my name is {str(name).strip()}")
    if dob and str(dob).strip():
        parts.append(f"my date of birth is {str(dob).strip()}")
    if not parts:
        return ""
    said = " and ".join(parts)
    if outcome == "failed":
        return (f"Earlier I already told you {said}, but the automated "
                f"verification could not match it. Please use what I gave you "
                f"and confirm it with me rather than asking again.")
    return (f"Earlier I already told you {said}. Please use that and confirm "
            f"it with me rather than asking again.")


def carryover_messages(name=None, dob=None, outcome="failed"):
    """The carryover note wrapped as HumanMessage(s) for conversation_history;
    empty list when there is nothing to carry. A HumanMessage is always a safe
    _history_window boundary, so appending it never orphans a tool message."""
    note = carryover_note(name, dob, outcome)
    return [HumanMessage(content=note)] if note else []
