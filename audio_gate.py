"""Pure decision helpers for the noise gate and the voice-print echo check.

No torch / sounddevice / resemblyzer imports here on purpose: these are the
numeric decisions behind ISSUE 1 (barge-in gate) and ISSUE 2 (echo bias), so
they live in a dependency-light module the test suite can exercise directly
(agent.py imports torch at module load and cannot be imported in a plain test).

agent.py owns the env-configured constants and passes them in, so these stay
pure functions of their arguments.
"""


def required_gate_db(base_margin_db, agent_speaking, relax_db, floor_db):
    """dB-above-noise-floor a candidate must beat to START a speech run.

    - Not speaking: the normal gate (`base_margin_db`) — ambient noise still
      can't open a turn.
    - Agent speaking (barge-in): relax the bar toward ~0 so even a QUIET real
      interruption can start a candidate run; the voice-print echo check is the
      real echo-vs-user decider, not loudness. `relax_db` is subtracted from
      the base margin and the result is floored at `floor_db` (default ~0).
    """
    if not agent_speaking:
        return base_margin_db
    return max(floor_db, base_margin_db - relax_db)


def absolute_echo_decision(best_tts, best_mic, has_user_refs,
                           tts_thr, mic_thr, early_band, early_bias):
    """Fallback echo decision when the relative (agent-vs-user cluster) check
    can't be used — i.e. no user profile yet, or the clusters are too close.

    Returns (is_echo, used_early_bias).

    Base rule: echo if the clip matches the agent's clean-TTS refs at/above
    `tts_thr` OR the mic-captured echo refs at/above `mic_thr`.

    Early-call bias (ISSUE 2): before any real user speech has been captured
    (`has_user_refs` is False) a near-threshold match is far more likely to be
    the agent's own echo than a genuine first user turn — a real caller usually
    sounds clearly different. So when `early_bias` is on and the best match is
    within `early_band` BELOW either threshold, call it echo. This biases
    borderline startup cases (e.g. the greeting echo that scored right at the
    line) toward ECHO instead of flipping to a false user turn.
    """
    is_echo = best_tts >= tts_thr or best_mic >= mic_thr
    if is_echo:
        return True, False
    if (not has_user_refs) and early_bias:
        if best_tts >= tts_thr - early_band or best_mic >= mic_thr - early_band:
            return True, True
    return False, False
