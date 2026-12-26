"""test_multilingual.py - Feature 8: Hindi / Hinglish (flag-gated).

Acceptance: a Hinglish transcript makes the Rime payload carry the Hindi `lang`
(and a Hindi voice - astra is English-only), and normalize_for_speech is NOT
applied to non-English text. Also proves the flag-OFF path is unchanged and that
Hindi emergencies are still caught.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import check, FAILED  # noqa: E402
import language_support as ls  # noqa: E402
import voice_controls as vc  # noqa: E402
from emergency import check_emergency  # noqa: E402

HINGLISH = "मुझे Dr. Patel के साथ kal subah appointment chahiye"


def on():
    os.environ["ENABLE_MULTILINGUAL"] = "true"


def off():
    os.environ.pop("ENABLE_MULTILINGUAL", None)


def test_acceptance_hinglish_payload_and_no_normalisation():
    on()
    try:
        st = ls.LanguageState()
        check("Hinglish transcript -> call language becomes hi", st.observe(HINGLISH, "hi") == "hi")
        p = vc.build_rime_payload("नमस्ते", lang=st.tts_lang())
        check("Rime payload carries lang=hi", p.get("lang") == "hi", p)
        check("...and a Hindi voice (astra is English-only)", p["speaker"] == "nadi" and p["modelId"] == "coda", p)
        raw = "Doctor Dr. Patel 9:00 AM MRN 004829"
        check("normalize_for_speech is NOT applied to Hindi text", ls.prepare_tts_text(raw, "hi") == raw)
        check("English text IS still normalised", "Doctor Patel" in ls.prepare_tts_text("Dr. Patel", "en"))
        check("None/unknown language -> English path (normalised)", "Doctor" in ls.prepare_tts_text("Dr. X", None))
    finally:
        off()


def test_flag_off_changes_nothing():
    off()
    st = ls.LanguageState()
    check("flag off: Hindi transcript does NOT switch language", st.observe(HINGLISH, "hi") == "en" and st.tts_lang() is None)
    check("flag off: STT request is exactly the old en-US one",
          ls.stt_options() == {"model": "nova-2", "language": "en-US", "smart_format": True}, ls.stt_options())
    st.set_default("Hindi")
    check("flag off: preferred language ignored", st.code == "en")


def test_stt_options_when_on():
    on()
    try:
        o = ls.stt_options()
        check("flag on: language detection requested", o.get("detect_language") is True and "language" not in o, o)
        check("flag on: does not use nova-2 'multi' (Spanish+English only)", o.get("language") != "multi")
    finally:
        off()


def test_preferred_language_default_and_stickiness():
    on()
    try:
        st = ls.LanguageState()
        st.set_default("Hindi")
        check("verified patient's stored Hindi is the default", st.code == "hi")
        st.observe("yes", "en")
        check("a short 'yes' never flips the language", st.code == "hi")
        st.observe("I would like to book an appointment tomorrow", "en")
        check("a clear English sentence switches back", st.code == "en")
        st.set_default("Hindi")
        check("preferred language no longer overrides once the caller has spoken", st.code == "en")
        st2 = ls.LanguageState(); st2.set_default("English")
        check("English preference stays English", st2.code == "en" and st2.tts_lang() is None)
    finally:
        off()


def test_detection_helpers():
    check("Devanagari -> hi", ls.detect_text_language("मुझे अपॉइंटमेंट चाहिए") == "hi")
    check("Romanised Hinglish (>=2 markers) -> hi", ls.detect_text_language("mujhe kal subah appointment chahiye") == "hi")
    check("plain English -> no evidence", ls.detect_text_language("I need an appointment tomorrow morning") is None)
    check("one marker alone is not enough", ls.detect_text_language("kal") is None)
    check("deepgram codes map", ls.code_from_deepgram("hi") == "hi" and ls.code_from_deepgram("en-US") == "en" and ls.code_from_deepgram(None) is None)
    check("LLM gets a Hindi instruction only for Hindi", "Devanagari" in ls.language_note("hi") and ls.language_note("en") == "")


def test_hindi_emergencies_are_not_missed():
    for t in ["मुझे सीने में दर्द हो रहा है", "mere pitaji ko seene mein dard hai", "saans nahi aa rahi", "वो बेहोश हो गया",
              "unhe dil ka daura pada", "bahut khoon beh raha hai"]:
        lvl, resp = check_emergency(t)
        check(f"Hindi level-1 emergency detected: {t!r}", lvl == 1 and resp, lvl)
    for t in ["mujhe tez bukhar hai", "सिर में चोट लगी है"]:
        lvl, _ = check_emergency(t)
        check(f"Hindi level-2 urgent detected: {t!r}", lvl == 2, lvl)
    for t in ["mujhe kal subah appointment chahiye", "doctor ka time kya hai", "मुझे अपॉइंटमेंट चाहिए"]:
        lvl, _ = check_emergency(t)
        check(f"benign Hindi is NOT an emergency: {t!r}", lvl == 0, lvl)
    check("English emergencies unchanged", check_emergency("I have chest pain")[0] == 1 and check_emergency("high fever")[0] == 2)


if __name__ == "__main__":
    print("=" * 50); print("test_multilingual.py"); print("=" * 50)
    test_acceptance_hinglish_payload_and_no_normalisation()
    test_flag_off_changes_nothing()
    test_stt_options_when_on()
    test_preferred_language_default_and_stickiness()
    test_detection_helpers()
    test_hindi_emergencies_are_not_missed()
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_multilingual PASSED"))
    sys.exit(1 if FAILED else 0)
