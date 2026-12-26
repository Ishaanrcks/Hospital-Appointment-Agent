"""test_scope_guard.py - Feature 1: topical guardrail / scope node.

Runs the REAL compiled LangGraph with a fake agent LLM and a fake scope
classifier (no API keys). Proves:
  out_of_scope   -> fixed refusal, agent LLM + tools never reached
  medical_advice -> fixed refusal, agent LLM + tools never reached
  in_scope       -> reaches the agent
  chest pain     -> still an EMERGENCY (scope classifier is never consulted)
plus: fail-open on classifier errors, context is given to the classifier,
trivial acks skip the classifier, and the classifier label can never leak into
speech through the streaming fallback.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import make_temp_db, teardown, check, FAILED  # noqa: E402

_tmp = make_temp_db()
import graph  # noqa: E402
import emergency  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.language_models.fake_chat_models import FakeListChatModel  # noqa: E402
from test_fakes import ScriptedChat, ScriptedScope, run_turn  # noqa: E402


def keyword_scope(text):
    t = text.lower()
    if "cricket" in t or "score" in t or "weather" in t:
        return "OTHER"
    if "medicine" in t or "headache" in t and "take" in t:
        return "ADVICE"
    return "HOSPITAL"


def build(agent_script, scope=None):
    agent = ScriptedChat(script=agent_script)
    g = graph.compile(llm=agent, tools=[], scope_llm=scope)
    return agent, g


def test_out_of_scope_refused():
    scope = ScriptedScope(keyword_scope)
    agent, _ = build([], scope)
    res, _h = run_turn(graph, [], "what's the cricket score?", call_id="c1")
    check("cricket -> refusal text spoken", res["text"] == graph.SCOPE_REFUSALS["out_of_scope"]["en"], res["text"])
    check("cricket -> intent out_of_scope", res["intent"] == "out_of_scope", res["intent"])
    check("cricket -> agent LLM never called", agent.cursor == 0 and not agent.seen)
    check("cricket -> not flagged as emergency", res["emergency"] is False)
    check("cricket -> run did not fail", res["failed"] is False)


def test_medical_advice_refused():
    scope = ScriptedScope(keyword_scope)
    agent, _ = build([], scope)
    res, _h = run_turn(graph, [], "what should I take for a headache?", call_id="c2")
    check("headache advice -> refusal", res["text"] == graph.SCOPE_REFUSALS["medical_advice"]["en"], res["text"])
    check("headache advice -> intent medical_advice", res["intent"] == "medical_advice", res["intent"])
    check("headache advice -> agent LLM never called", agent.cursor == 0)
    check("refusal offers booking, gives no drug name",
          "appointment" in res["text"].lower() and "paracetamol" not in res["text"].lower())


def test_in_scope_reaches_agent():
    scope = ScriptedScope(keyword_scope)
    agent, _ = build([AIMessage(content="Sure, Dr. Mehta has Thursday at two thirty.")], scope)
    res, _h = run_turn(graph, [], "I'd like to book with Dr. Mehta", call_id="c3")
    check("booking request -> agent answered", res["text"].startswith("Sure, Dr. Mehta"), res["text"])
    check("booking request -> agent LLM called once", agent.cursor == 1)
    check("booking request -> intent stays general", res["intent"] == "general", res["intent"])
    check("classifier was consulted once", len(scope.calls) == 1)


def test_emergency_still_wins_and_scope_never_consulted():
    import db
    db.start_call(call_id="c4"); db.start_call(call_id="c4b")
    scope = ScriptedScope(lambda t: "OTHER")   # would refuse EVERYTHING if consulted
    agent, _ = build([], scope)
    res, _h = run_turn(graph, [], "I'm having chest pain", call_id="c4")
    check("chest pain -> emergency flag", res["emergency"] is True, res)
    check("chest pain -> level-1 911 response", res["text"] == emergency.EMERGENCY_RESPONSES[1], res["text"])
    check("chest pain -> scope classifier never consulted", len(scope.calls) == 0)
    check("chest pain -> agent LLM never called", agent.cursor == 0)


def test_emergency_not_blocked_even_if_classifier_would_refuse_urgent_wording():
    scope = ScriptedScope(lambda t: "ADVICE")  # "advice-looking" emergency phrasing
    agent, _ = build([], scope)
    res, _h = run_turn(graph, [], "what should I take, I think I'm having a heart attack", call_id="c4b")
    check("advice-shaped emergency still routed as emergency", res["emergency"] is True and res["intent"].startswith("emergency"), res)


def test_trivial_acks_skip_classifier():
    scope = ScriptedScope(lambda t: "OTHER")
    agent, _ = build([AIMessage(content="Okay.")], scope)
    res, _h = run_turn(graph, [], "yes", call_id="c5")
    check("'yes' never refused", res["text"] == "Okay.", res["text"])
    check("'yes' did not call the classifier", len(scope.calls) == 0)


def test_classifier_context_includes_assistant_question():
    scope = ScriptedScope(lambda t: "HOSPITAL")
    agent, _ = build([AIMessage(content="Thanks, Rahul.")], scope)
    from langchain_core.messages import HumanMessage
    hist = [HumanMessage(content="hi"), AIMessage(content="Can I get your full name please?")]
    run_turn(graph, hist, "Rahul Sharma", call_id="c6")
    seen = scope.calls[0][-1].content
    check("classifier sees the assistant's last question", "Can I get your full name please?" in seen, seen)
    check("classifier sees the latest caller message", seen.rstrip().endswith("Rahul Sharma"), seen)


def test_fail_open_on_error_and_junk():
    class Boom:
        def invoke(self, m):
            raise RuntimeError("deepseek down")
    agent, _ = build([AIMessage(content="Hello, how can I help?")], Boom())
    res, _h = run_turn(graph, [], "tell me about appointments please", call_id="c7")
    check("classifier exception -> fail open, agent answers", res["text"] == "Hello, how can I help?", res["text"])
    scope = ScriptedScope(lambda t: "banana")
    agent2, _ = build([AIMessage(content="Hi there.")], scope)
    res2, _h = run_turn(graph, [], "tell me about appointments please", call_id="c7b")
    check("unparseable label -> fail open", res2["text"] == "Hi there.", res2["text"])


def test_label_prefix_parsing_survives_max_tokens_truncation():
    P = graph._scope_label_from_text
    check("HOSPITAL/HOS/IN -> in_scope", P("HOSPITAL") == "in_scope" and P("HOS") == "in_scope" and P("in") == "in_scope")
    check("ADVICE/ADV -> medical_advice", P("ADVICE") == "medical_advice" and P("adv") == "medical_advice")
    check("OTHER/OTH -> out_of_scope", P("OTHER") == "out_of_scope" and P("oth") == "out_of_scope")
    check("junk -> None", P("banana") is None and P("") is None)


def test_label_never_leaks_into_speech_via_stream_fallback():
    # A STREAMING-capable scope model (emits on_chat_model_stream chunks) + an agent
    # LLM that crashes: the old fallback would have spoken the classifier's label.
    scope = FakeListChatModel(responses=["HOSPITAL"])
    class Crash(ScriptedChat):
        def _generate(self, *a, **k):
            raise RuntimeError("agent llm down")
    g = graph.compile(llm=Crash(), tools=[], scope_llm=scope)
    res, _h = run_turn(graph, [], "book me an appointment please", call_id="c8")
    check("classifier label not spoken when the agent fails", res["text"] == "", repr(res["text"]))
    check("failure is reported so agent.py can apologise", res["failed"] is True, res)


def test_scope_guard_can_be_disabled():
    os.environ["SCOPE_GUARD"] = "false"
    try:
        scope = ScriptedScope(lambda t: "OTHER")
        agent, _ = build([AIMessage(content="Answer.")], scope)
        res, _h = run_turn(graph, [], "what's the cricket score?", call_id="c9")
        check("SCOPE_GUARD=false -> classifier skipped", len(scope.calls) == 0 and res["text"] == "Answer.", res)
    finally:
        os.environ.pop("SCOPE_GUARD", None)


def test_hindi_refusal_selected_by_language():
    scope = ScriptedScope(keyword_scope)
    build([], scope)
    res, _h = run_turn(graph, [], "what's the cricket score?", call_id="c10", language="hi")
    check("language=hi -> Hindi refusal", res["text"] == graph.SCOPE_REFUSALS["out_of_scope"]["hi"], res["text"])
    res2, _h = run_turn(graph, [], "what's the cricket score?", call_id="c10b", language="xx")
    check("unknown language -> English refusal", res2["text"] == graph.SCOPE_REFUSALS["out_of_scope"]["en"], res2["text"])


def test_web_search_not_bound_by_default():
    names = {t.name for t in graph.build_tools()}
    check("web_search NOT in default tool list", "web_search" not in names, sorted(names))
    os.environ["ENABLE_WEB_SEARCH"] = "true"
    try:
        names2 = {t.name for t in graph.build_tools()}
        check("web_search bound only when ENABLE_WEB_SEARCH=true", "web_search" in names2)
    finally:
        os.environ.pop("ENABLE_WEB_SEARCH", None)


if __name__ == "__main__":
    print("=" * 50)
    print("test_scope_guard.py")
    print("=" * 50)
    test_out_of_scope_refused()
    test_medical_advice_refused()
    test_in_scope_reaches_agent()
    test_emergency_still_wins_and_scope_never_consulted()
    test_emergency_not_blocked_even_if_classifier_would_refuse_urgent_wording()
    test_trivial_acks_skip_classifier()
    test_classifier_context_includes_assistant_question()
    test_fail_open_on_error_and_junk()
    test_label_prefix_parsing_survives_max_tokens_truncation()
    test_label_never_leaks_into_speech_via_stream_fallback()
    test_scope_guard_can_be_disabled()
    test_hindi_refusal_selected_by_language()
    test_web_search_not_bound_by_default()
    teardown(_tmp)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_scope_guard PASSED"))
    sys.exit(1 if FAILED else 0)
