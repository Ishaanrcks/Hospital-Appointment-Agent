"""test_repeat.py - Feature 3: repeat-last-utterance handler.

Acceptance: set a known last reply, feed "can you repeat that?", assert the EXACT
same string is spoken (speak is mocked and captures its argument) and that no
LLM / graph call was made.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import check, FAILED  # noqa: E402
import voice_controls as vc  # noqa: E402

LAST = "Your MRN is 004829, and your appointment is Thursday at 2:30 PM with Dr. Mehta."


def run(transcript, last=LAST, lang=None):
    st = vc.DeliveryState()
    if last:
        st.remember_reply(last, lang)
    spoken = []

    def speak(text, token, language=None):
        spoken.append((text, token, language))
        return True
    out = vc.handle_controls(transcript, st, speak, my_token=7)
    return out, spoken, st


def test_exact_replay_no_llm():
    import graph
    def boom(*a, **k):
        raise AssertionError("LLM/graph must not be called for a repeat request")
    real = graph.run_agent
    graph.run_agent = boom
    try:
        out, spoken, _ = run("can you repeat that?")
    finally:
        graph.run_agent = real
    check("replays the EXACT last line, byte for byte", spoken and spoken[0][0] == LAST, spoken)
    check("spoken exactly once", len(spoken) == 1)
    check("uses the segment's own token (barge-in fencing preserved)", spoken[0][1] == 7)
    check("logged as intent 'repeat', completed", out == (LAST, "repeat", True), out)


def test_phrases_that_must_repeat():
    for t in ["can you repeat that", "Could you please say that again?", "pardon", "Pardon me?",
              "come again", "sorry?", "what?", "huh", "I didn't catch that", "I couldn't hear you",
              "repeat that please", "say it again", "can you repeat the time", "one more time",
              "what was that", "Sorry, what did you say"]:
        out, spoken, _ = run(t)
        check(f"repeat: {t!r}", bool(spoken) and spoken[0][0] == LAST, spoken)


def test_phrases_that_must_NOT_repeat():
    for t in ["I need to repeat my prescription", "repeat appointment", "what was that medication called",
              "what is my balance", "I want to book an appointment", "yes", "no",
              "can you repeat the whole history of my condition and also my prescription list please now"]:
        out, spoken, _ = run(t)
        check(f"NOT a repeat: {t!r}", out is None and not spoken, spoken)


def test_nothing_to_repeat_yet():
    out, spoken, _ = run("pardon", last=None)
    check("no prior reply -> polite line, not silence/crash", spoken and spoken[0][0] == vc.NOTHING_YET, spoken)


def test_filler_and_acks_never_replace_the_last_answer():
    out, spoken, st = run("say that again")
    check("the replay itself does not overwrite the stored reply", st.last_reply() == (LAST, None))
    st2 = vc.DeliveryState()
    st2.remember_reply("")           # empty / whitespace is ignored
    st2.remember_reply("   ")
    check("blank text is never remembered", st2.last_reply() is None)


def test_language_of_the_original_reply_is_kept():
    out, spoken, _ = run("pardon", lang="hi")
    check("replay is spoken in the language it was first said in", spoken[0][2] == "hi", spoken)


def test_interrupted_replay_reports_not_completed():
    st = vc.DeliveryState(); st.remember_reply(LAST)
    out = vc.handle_controls("pardon", st, lambda t, k, l=None: False, 3)
    check("barge-in during the replay -> completed False", out[2] is False, out)


if __name__ == "__main__":
    print("=" * 50); print("test_repeat.py"); print("=" * 50)
    test_exact_replay_no_llm()
    test_phrases_that_must_repeat()
    test_phrases_that_must_NOT_repeat()
    test_nothing_to_repeat_yet()
    test_filler_and_acks_never_replace_the_last_answer()
    test_language_of_the_original_reply_is_kept()
    test_interrupted_replay_reports_not_completed()
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_repeat PASSED"))
    sys.exit(1 if FAILED else 0)
