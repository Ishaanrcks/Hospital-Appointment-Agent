# This is a sample Python script.

# Press ⌃R to execute it or replace it with your code.
# Press Double ⇧ to search everywhere for classes, files, tool windows, actions, and settings.


def print_hi(name):
    # Use a breakpoint in the code line below to debug your script.
    print(f'Hi, {name}')  # Press ⌘F8 to toggle the breakpoint.


# Press the green button in the gutter to run the script.
if __name__ == '__main__':
    print_hi('PyCharm')

# See PyCharm help at https://www.jetbrains.com/help/pycharm/
import sounddevice as sd
import numpy as np
import time

SAMPLE_RATE = 16000   # 16kHz — standard for speech models
CHANNELS    = 1       # mono
FRAME_MS    = 30      # 30ms per frame
FRAME_SIZE  = int(SAMPLE_RATE * FRAME_MS / 1000)  # = 480 samples

print("Microphone open at 16kHz mono.")
print("Speak into your mic — you will see audio levels.")
print("Press Ctrl+C to stop.\n")

def callback(indata, frames, time_info, status):
    if status:
        print("Warning:", status)
    # indata shape: (480, 1)  — 480 samples, 1 channel
    mono = indata[:, 0]                    # flatten to 1D
    rms  = float(np.sqrt(np.mean(mono**2))) # volume level
    bars = int(rms * 300)                  # scale for display
    bar  = "#" * min(bars, 40)
    print(f"  Level: [{bar:<40}] {rms:.4f}", end="\r")

stream = sd.InputStream(
    samplerate = SAMPLE_RATE,
    channels   = CHANNELS,
    dtype      = "float32",
    blocksize  = FRAME_SIZE,   # 30ms frames
    callback   = callback
)

with stream:
    while True:
        time.sleep(0.1)