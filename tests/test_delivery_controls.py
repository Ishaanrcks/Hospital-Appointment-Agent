"""test_delivery_controls.py - Feature 4: speak slower / louder on command.

(a) the Rime payload carries the SLOW control when slow mode is on and is
    byte-identical to the original request when it is not;
(b) the gain+clip math stays inside [-1, 1].
Plus the regression guard for the guide's error: `speedAlpha` is the OPPOSITE
direction on Coda (verified in Rime's docs), so it must never be sent.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import check, FAILED  # noqa: E402
import voice_controls as vc  # noqa: E402

ORIGINAL_DEFAULT = {"text": "Hello.", "speaker": "astra", "modelId": "coda",
                    "audioFormat": "pcm", "samplingRate": 22050}


def say(transcript, st, last="Your appointment is Thursday at 2:30 PM."):
    if last and st.last_reply() is None:
        st.remember_reply(last)
    seen = []

    def speak(text, token, lang=None):
        seen.append({"text": text, "speed": st.speech_speed, "gain": st.volume_gain})
        return True
    out = vc.handle_controls(transcript, st, speak, 1)
    return out, seen


def test_default_payload_is_unchanged():
    check("default payload == the exact dict agent.py used to build",
          vc.build_rime_payload("Hello.") == ORIGINAL_DEFAULT, vc.build_rime_payload("Hello."))
    check("speed 1.0 -> no speed key at all", "timeScaleFactor" not in vc.build_rime_payload("x", 1.0))


def test_slow_payload_uses_timeScaleFactor_above_one():
    p = vc.build_rime_payload("x", 1.3)
    check("slow mode -> timeScaleFactor present and > 1.0 (slower on Coda)", p.get("timeScaleFactor") == 1.3, p)
    check("other fields untouched (coda/astra/pcm/22050)",
          (p["modelId"], p["speaker"], p["audioFormat"], p["samplingRate"]) == ("coda", "astra", "pcm", 22050))
    for sp in (0.85, 1.0, 1.3, 1.6):
        check(f"speedAlpha is NEVER sent (speed={sp})", "speedAlpha" not in vc.build_rime_payload("x", sp))
    check("every level stays inside Rime's accepted 0.4-2.5 range",
          all(0.4 <= s <= 2.5 for s in vc.SPEED_LEVELS), vc.SPEED_LEVELS)
    check("faster uses a value BELOW 1.0", vc.build_rime_payload("x", 0.85)["timeScaleFactor"] < 1.0)


def test_slower_command_end_to_end():
    st = vc.DeliveryState()
    out, seen = say("can you slow down", st)
    check("'slow down' replays the last line (verbatim) ...", out[0] == "Your appointment is Thursday at 2:30 PM.", out)
    check("... and the slower setting was applied BEFORE speaking", seen[0]["speed"] == 1.3, seen)
    out, seen = say("slower please", st)
    check("asking again slows further (1.6)", seen[0]["speed"] == 1.6, seen)
    out, seen = say("even slower", st)
    check("capped at the safe maximum, never beyond", seen[0]["speed"] == 1.6, seen)
    out, seen = say("speak normally", st)
    check("'speak normally' resets speed AND volume", st.speech_speed == 1.0 and st.volume_gain == 1.0 and out[1] == "delivery", (out, st.speech_speed))


def test_say_that_again_slowly_is_verbatim_and_slower():
    st = vc.DeliveryState()
    out, seen = say("say that again slowly", st)
    check("replays verbatim", out[0] == "Your appointment is Thursday at 2:30 PM." and out[1] == "repeat", out)
    check("and slower in the same breath", seen[0]["speed"] == 1.3, seen)


def test_louder_and_quieter():
    st = vc.DeliveryState()
    out, seen = say("speak up please", st)
    check("'speak up' -> louder + replays", seen[0]["gain"] == 1.5 and out[1] == "repeat", (out, seen))
    out, seen = say("louder", st)
    check("louder again -> capped at 2.0", seen[0]["gain"] == 2.0, seen)
    out, seen = say("louder", st)
    check("cannot exceed the cap", seen[0]["gain"] == 2.0 and st.volume_gain <= vc.MAX_GAIN)
    out, seen = say("that's too loud", st)
    check("'too loud' steps down", st.volume_gain == 1.5, st.volume_gain)


def test_speed_up_vs_speak_up_are_different_commands():
    a = vc.parse_delivery_command("speed up")
    b = vc.parse_delivery_command("speak up")
    check("'speed up' = faster, not louder", a == {"speed": "faster"}, a)
    check("'speak up' = louder, not faster", b == {"volume": "louder"}, b)


def test_no_false_triggers():
    for t in ["my father walks slower now since the surgery", "I want to book an appointment",
              "what is the loudest ward", "yes", "the doctor spoke too fast during my last visit and I did not understand the plan at all today"]:
        check(f"not a delivery command: {t[:40]!r}", vc.parse_delivery_command(t) is None, vc.parse_delivery_command(t))


def test_gain_clip_math():
    loud = np.array([-1.0, -0.6, 0.0, 0.4, 0.9, 1.0], dtype=np.float32)
    out = vc.apply_gain(loud, 2.0)
    check("loud input * gain stays inside [-1, 1]", float(out.min()) >= -1.0 and float(out.max()) <= 1.0, out)
    check("values that fit are scaled exactly", abs(out[3] - 0.8) < 1e-6 and abs(out[1] + 1.0) < 1e-6, out)
    check("gain above the cap is limited to the cap", np.allclose(vc.apply_gain(loud, 50.0), vc.apply_gain(loud, 2.0)))
    check("input array is not modified", loud[4] == np.float32(0.9))
    check("gain 1.0 is an exact no-op", np.array_equal(vc.apply_gain(loud, 1.0), loud))
    big = np.random.uniform(-1, 1, 5000).astype(np.float32)
    check("random full-scale audio never exceeds full scale", float(np.abs(vc.apply_gain(big, 2.0)).max()) <= 1.0)


def test_hindi_uses_a_hindi_voice_not_astra():
    p = vc.build_rime_payload("namaste", lang="hi")
    check("hi -> Hindi voice + lang=hi (astra is English-only)", p["speaker"] == "nadi" and p["lang"] == "hi", p)
    check("unknown language falls back to English safely", vc.build_rime_payload("x", lang="zz")["speaker"] == "astra")
    check("English adds no lang key (payload unchanged)", "lang" not in vc.build_rime_payload("x", lang="en"))


if __name__ == "__main__":
    print("=" * 50); print("test_delivery_controls.py"); print("=" * 50)
    test_default_payload_is_unchanged()
    test_slow_payload_uses_timeScaleFactor_above_one()
    test_slower_command_end_to_end()
    test_say_that_again_slowly_is_verbatim_and_slower()
    test_louder_and_quieter()
    test_speed_up_vs_speak_up_are_different_commands()
    test_no_false_triggers()
    test_gain_clip_math()
    test_hindi_uses_a_hindi_voice_not_astra()
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_delivery_controls PASSED"))
    sys.exit(1 if FAILED else 0)
