"""test_web_audio.py — pure PCM-conversion + mic-mute logic for the web seam.

No FastAPI / audio hardware / network needed; numpy only.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import check, FAILED  # noqa: E402
from web_audio import pcm16_to_float32, float32_to_pcm16, incoming_mic_frame  # noqa: E402


def test_round_trip():
    # Known Int16 samples survive a PCM16 -> float32 -> PCM16 round trip.
    src = np.array([0, 1000, -1000, 32767, -32768, 12345], dtype="<i2")
    f = pcm16_to_float32(src.tobytes())
    check("decode stays in [-1, 1]", float(np.max(np.abs(f))) <= 1.0, np.max(np.abs(f)))
    back = np.frombuffer(float32_to_pcm16(f), dtype="<i2")
    # Allow 1 LSB of rounding error from the asymmetric /32768 vs *32767 scaling.
    check("round trip within 1 LSB", int(np.max(np.abs(back.astype(int) - src.astype(int)))) <= 1,
          (src.tolist(), back.tolist()))


def test_clipping():
    # Out-of-range float32 is clipped, never wrapped around.
    out = np.frombuffer(float32_to_pcm16(np.array([2.0, -2.0, 1.0, -1.0], dtype=np.float32)), dtype="<i2")
    check("positive overshoot clips to +32767", out[0] == 32767, out[0])
    check("negative overshoot clips to -32767 (no wrap to +)", out[1] == -32767, out[1])


def test_empty_inputs():
    check("empty bytes -> empty float32", pcm16_to_float32(b"").size == 0)
    check("empty float32 -> empty bytes", float32_to_pcm16(np.zeros(0, dtype=np.float32)) == b"")
    check("odd trailing byte is dropped, not fatal", pcm16_to_float32(b"\x01\x02\x03").size == 1)


def test_mute_gate():
    pcm = np.array([100, -100, 200], dtype="<i2").tobytes()
    live = incoming_mic_frame(pcm, muted=False)
    check("unmuted frame decodes and is forwarded", live is not None and live.size == 3, live)
    check("muted frame is dropped (None)", incoming_mic_frame(pcm, muted=True) is None)
    check("empty unmuted frame is dropped (None)", incoming_mic_frame(b"", muted=False) is None)


if __name__ == "__main__":
    print("=" * 50)
    print("test_web_audio.py")
    print("=" * 50)
    test_round_trip()
    test_clipping()
    test_empty_inputs()
    test_mute_gate()
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_web_audio PASSED"))
    sys.exit(1 if FAILED else 0)
