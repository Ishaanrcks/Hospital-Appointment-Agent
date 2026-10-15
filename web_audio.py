"""Pure audio helpers for the web front-end (server.py).

No FastAPI / sounddevice / torch imports here on purpose: these are the only
bits of new web logic with real edge cases (PCM conversion, clipping, the
mute gate), so they live in a dependency-light module that the test suite can
import and exercise with numpy alone — no network, no audio hardware.

Conventions mirror agent.py's own Rime decode: inbound Int16 LE PCM is scaled
by 1/32768 to float32; outbound float32 is clipped to [-1, 1] and scaled by
32767 back to Int16 LE.
"""
import numpy as np


def pcm16_to_float32(data: bytes) -> np.ndarray:
    """Little-endian Int16 PCM bytes -> mono float32 ndarray in [-1, 1)."""
    if not data:
        return np.zeros(0, dtype=np.float32)
    # Trailing odd byte (a partial sample) is dropped rather than crashing.
    if len(data) % 2:
        data = data[:-1]
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def float32_to_pcm16(audio) -> bytes:
    """Mono float32 samples -> little-endian Int16 PCM bytes, clipped to range."""
    arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return b""
    clipped = np.clip(arr, -1.0, 1.0)
    return np.round(clipped * 32767.0).astype("<i2").tobytes()


def incoming_mic_frame(data: bytes, muted: bool):
    """Decode one inbound browser mic frame for feeding into the agent's ring.

    Returns a float32 ndarray, or None when the frame must NOT be fed — i.e.
    the mic is muted or the frame is empty. Keeping this gate here (rather than
    inline in the socket loop) makes the mute behaviour unit-testable.
    """
    if muted or not data:
        return None
    frame = pcm16_to_float32(data)
    return frame if frame.size else None
