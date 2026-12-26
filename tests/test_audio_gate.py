"""test_audio_gate.py — pure gate / echo-decision logic (ISSUE 1 & ISSUE 2).

No audio hardware / torch; just the numeric decisions agent.py delegates to.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import check, FAILED  # noqa: E402
from audio_gate import required_gate_db, absolute_echo_decision  # noqa: E402


def test_required_gate_db():
    # Not speaking → the normal gate is unchanged (ambient noise can't open a turn).
    check("idle: required margin == base", required_gate_db(4.0, False, relax_db=6.0, floor_db=0.0) == 4.0)
    # Speaking + large relax → bar drops to the floor (~0), so a quiet barge-in gets through.
    check("barge-in: relax >= base → floor (~0dB)",
          required_gate_db(4.0, True, relax_db=6.0, floor_db=0.0) == 0.0,
          required_gate_db(4.0, True, relax_db=6.0, floor_db=0.0))
    # Partial relax still lowers the bar but not below the floor.
    check("barge-in: partial relax lowers the bar", required_gate_db(4.0, True, relax_db=1.5, floor_db=0.0) == 2.5)
    check("barge-in: floor is a hard minimum", required_gate_db(4.0, True, relax_db=10.0, floor_db=0.5) == 0.5)


def test_absolute_echo_decision():
    TTS, MIC, BAND = 0.68, 0.80, 0.06

    def dec(tts, mic, has_user, bias=True):
        return absolute_echo_decision(tts, mic, has_user, tts_thr=TTS, mic_thr=MIC,
                                      early_band=BAND, early_bias=bias)

    # Clear matches → echo (not via early bias).
    check("tts at threshold → ECHO", dec(0.68, 0.0, False) == (True, False))
    check("mic above threshold → ECHO", dec(0.0, 0.85, False) == (True, False))

    # Borderline just-below threshold, no user profile yet → early-bias ECHO.
    # (0.66 < 0.68 but within 0.06 band → the greeting-echo case.)
    check("early borderline (no user profile) → ECHO via bias", dec(0.66, 0.0, False) == (True, True), dec(0.66, 0.0, False))

    # Far below threshold → user, even with no profile.
    check("far below threshold → user", dec(0.50, 0.0, False) == (False, False))

    # Once a user profile exists, the early bias does NOT apply (relative path
    # owns the close calls; a borderline here stays 'user').
    check("borderline WITH user profile → user (no bias)", dec(0.66, 0.0, True) == (False, False))

    # Early bias disabled → borderline stays user.
    check("early bias off → borderline user", dec(0.66, 0.0, False, bias=False) == (False, False))


if __name__ == "__main__":
    print("=" * 50)
    print("test_audio_gate.py")
    print("=" * 50)
    test_required_gate_db()
    test_absolute_echo_decision()
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_audio_gate PASSED"))
    sys.exit(1 if FAILED else 0)
