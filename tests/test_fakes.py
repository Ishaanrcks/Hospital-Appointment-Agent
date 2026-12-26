"""Shared fakes for graph-level tests (no API keys, no microphone, no network).

* ScriptedChat  - a chat model that replays a fixed list of AIMessages and RAISES
                  if it is called more often than scripted. That makes "the LLM was
                  never reached" assertions meaningful.
* ScriptedScope - a stand-in for the one-word scope classifier.
* tool_call()   - build an AIMessage carrying a tool call.
* run_turn()    - run ONE caller turn through graph.run_agent the same way
                  agent.get_llm_response does, carrying history between turns.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from pydantic import Field  # noqa: E402

_ids = iter(range(1, 10_000))


def tool_call(name, **args):
    """An AIMessage that asks the graph to run one tool."""
    return AIMessage(content="", tool_calls=[
        {"name": name, "args": args, "id": f"call_{next(_ids)}"}])


class ScriptedChat(BaseChatModel):
    script: list = Field(default_factory=list)
    seen: list = Field(default_factory=list)
    cursor: int = 0

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        if self.cursor >= len(self.script):
            raise AssertionError("ScriptedChat called more times than scripted")
        msg = self.script[self.cursor]
        self.cursor += 1
        if callable(msg):
            msg = msg(messages)
        return ChatResult(generations=[ChatGeneration(message=msg)])


class ScriptedScope:
    """label_for(text) -> 'HOSPITAL' | 'ADVICE' | 'OTHER' (or raises / returns junk)."""

    def __init__(self, label_for):
        self.label_for = label_for
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        text = messages[-1].content
        latest = text.rsplit("Latest caller message:", 1)[-1].strip()
        return AIMessage(content=self.label_for(latest))


def run_turn(graph_mod, history, text, *, call_id, patient_id=1, verified=True,
             token=0, getter=None, language=None):
    """One caller turn. Returns (result_dict, new_history)."""
    state = {
        "messages": list(history) + [HumanMessage(content=text)],
        "call_id": call_id,
        "patient_id": patient_id if verified else None,
        "verified": bool(verified),
        "active_intent": "general",
        "context_block": "",
    }
    if language:
        state["language"] = language
    res = graph_mod.run_agent(state, token, getter or (lambda: token))
    return res, list(res.get("messages") or state["messages"])
