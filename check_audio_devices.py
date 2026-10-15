#!/usr/bin/env python3
"""List available audio devices to fix PaMacCore errors."""
import sounddevice as sd

print("\n🎵 Available Audio Devices:\n")
devices = sd.query_devices()

for i, device in enumerate(devices):
    print(f"Device {i}: {device['name']}")
    print(f"  Input channels:  {device['max_input_channels']}")
    print(f"  Output channels: {device['max_output_channels']}")
    print(f"  Sample rate:     {device['default_samplerate']} Hz")
    print()

print("\nDefault devices:")
print(f"  Input:  Device {sd.default.device[0]} ({devices[sd.default.device[0]]['name']})")
print(f"  Output: Device {sd.default.device[1]} ({devices[sd.default.device[1]]['name']})")

print("\n💡 To fix the error:")
print("   1. Identify the output device number above (usually 'External Speakers' or 'MacBook Pro Speakers')")
print("   2. In agent.py, change: sd.play(..., device=None)")
print("   3. To: sd.play(..., device=<device_number>)")
print("   Example: sd.play(..., device=1)")
