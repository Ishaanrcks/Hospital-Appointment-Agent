import sounddevice as sd
import numpy as np
import threading
import time
import torch
import os
import io
import wave
import datetime
from collections import deque
from deepgram import DeepgramClient, PrerecordedOptions

SAMPLE_RATE = 16000
CHANNELS = 1
FRAME_SIZE = 480
SPEECH_THRESHOLD = 0.65
SILENCE_MS = 1200

# ── Deepgram client ───────────────────────
DEEPGRAM_API_KEY = os.environ.get("DEEPGRAM_API_KEY")
dg_client = DeepgramClient(DEEPGRAM_API_KEY)

# ── Load Silero VAD ───────────────────────
print("Loading Silero VAD...")
model, _ = torch.hub.load(
    repo_or_dir='snakers4/silero-vad',
    model='silero_vad',
    force_reload=False,
    trust_repo=True
)
print("Silero VAD ready.")


# ── Ring Buffer ───────────────────────────
class RingBuffer:
    def __init__(self, capacity=32000):
        self.buf = deque(maxlen=capacity)
        self.lock = threading.Lock()

    def push(self, chunk):
        with self.lock:
            self.buf.extend(chunk.tolist())

    def read(self, n):
        with self.lock:
            if len(self.buf) < n:
                return None
            return np.array(
                [self.buf.popleft() for _ in range(n)],
                dtype=np.float32
            )


ring = RingBuffer()
print("Pre-processor bypassed — raw audio direct to VAD.")


# ── numpy array → WAV bytes ───────────────
def numpy_to_wav_bytes(audio_np):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        pcm = (audio_np * 32767).astype(np.int16)
        wf.writeframes(pcm.tobytes())
    buf.seek(0)
    return buf.read()


# ── on_segment: save + send to Deepgram ──
def on_segment(audio):
    duration_ms = len(audio) / SAMPLE_RATE * 1000

    # Save WAV so you can listen to what Deepgram receives
    timestamp = datetime.datetime.now().strftime("%H%M%S")
    filename = f"debug_{timestamp}_{int(duration_ms)}ms.wav"
    wav_bytes = numpy_to_wav_bytes(audio)
    with open(filename, 'wb') as f:
        f.write(wav_bytes)
    print(f"\n  [DEBUG] Saved → {filename}  (open in QuickTime to listen)")

    print(f"  [STT]  Sending {duration_ms:.0f}ms to Deepgram...")
    try:
        options = PrerecordedOptions(
            model="nova-2",
            language="en-US",
            smart_format=True,
        )
        response = dg_client.listen.prerecorded.v("1").transcribe_file(
            {"buffer": wav_bytes, "mimetype": "audio/wav"},
            options
        )
        transcript = (response.results.channels[0]
                      .alternatives[0].transcript)
        if transcript.strip():
            print(f"  [STT]  \"{transcript}\"")
            print(f"  [→]    Ready for intent classifier\n")
        else:
            print("  [STT]  Empty — check the WAV file\n")
    except Exception as e:
        print(f"  [STT]  Error: {e}\n")


# ── VAD state ─────────────────────────────
speaking = False
speech_buffer = []
silence_start = None


def score_frame(frame):
    if len(frame) != 512:
        frame = np.resize(frame, 512)
    tensor = torch.FloatTensor(frame).unsqueeze(0)
    with torch.no_grad():
        return model(tensor, SAMPLE_RATE).item()


def vad_reader():
    global speaking, speech_buffer, silence_start
    print("Listening — speak a full sentence then pause.\n")
    while True:
        frame = ring.read(512)
        if frame is None:
            time.sleep(0.01)
            continue
        prob = score_frame(frame)
        now = time.time()
        bar = "#" * int(prob * 20)
        print(f"  VAD [{bar:<20}] {prob:.2f}", end="\r")

        if prob >= SPEECH_THRESHOLD:
            if not speaking:
                print(f"\n  [VAD] Speech START")
                speaking = True
            speech_buffer.append(frame.copy())
            silence_start = None
        else:
            if speaking:
                if silence_start is None:
                    silence_start = now
                elif (now - silence_start) * 1000 > SILENCE_MS:
                    audio = np.concatenate(speech_buffer)
                    duration_ms = len(audio) / SAMPLE_RATE * 1000
                    if duration_ms > 800:
                        threading.Thread(
                            target=on_segment,
                            args=(audio,),
                            daemon=True
                        ).start()
                    else:
                        print(f"  [VAD] Too short ({duration_ms:.0f}ms) — ignored")
                    speech_buffer = []
                    speaking = False
                    silence_start = None


# ── Mic Callback — RAW, no pre-processing ─
def mic_callback(indata, frames, time_info, status):
    if status:
        print("Mic warning:", status)
    mono = indata[:, 0]  # raw audio straight to buffer
    ring.push(mono)


# ── Main ──────────────────────────────────
t = threading.Thread(target=vad_reader, daemon=True)
t.start()

try:
    stream = sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype="float32",
        blocksize=FRAME_SIZE,
        callback=mic_callback
    )
    print("Pipeline started. Press Ctrl+C to stop.\n")
    with stream:
        while True:
            time.sleep(0.1)
except KeyboardInterrupt:
    print("\nStopped.")