import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from emergency import check_emergency, EMERGENCY_RESPONSES  # noqa: E402
test_cases = [
    # (transcript, expected_level)
    ("I have chest pain and I can't breathe",  1),
    ("I think I'm having a heart attack",       1),
    ("I have a severe headache and high fever", 2),
    ("I want to book an appointment",           0),
    ("What time does the clinic open?",         0),
    ("My father collapsed at home",             1),
    ("I have a deep cut on my arm",             2),
    ("Who is the best doctor here?",            0),
]

print("=" * 60)
print("EMERGENCY DETECTION — TEST RESULTS")
print("=" * 60)

all_passed = True
for transcript, expected in test_cases:
    level, response = check_emergency(transcript)
    status = "✅ PASS" if level == expected else "❌ FAIL"
    if level != expected:
        all_passed = False
    label = (
        f"Level {level} emergency"
        if level > 0 else "Normal — no emergency"
    )
    print(f"\n{status} [{label}]")
    print(f"  Input: \"{transcript}\"")
    if response:
        print(f"  Response: \"{response[:60]}...\"")

# ── Emergency numbers must be India's (112 / 102), never US 911 ──
for lvl, resp in EMERGENCY_RESPONSES.items():
    if "911" in resp:
        print(f"❌ FAIL [Level {lvl}] response still mentions 911: {resp!r}")
        all_passed = False
    if "112" not in resp or "102" not in resp:
        print(f"❌ FAIL [Level {lvl}] response missing India numbers 112/102: {resp!r}")
        all_passed = False

print("\n" + "=" * 60)
print("All passed!" if all_passed else "Some failed — review above.")
print("=" * 60)
sys.exit(0 if all_passed else 1)