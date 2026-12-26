import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from normalize import normalize_for_speech  # noqa: E402

# Hospital test fixtures.
# normalize_for_speech leaves plain numbers as DIGITS (TTS reads "25" and
# "150" correctly on its own) and only spells out formats TTS would otherwise
# mangle: times, dates, and the MRN digit-string. "MRN" itself is spelled
# "M R N" so Rime says the three letters instead of "murn". These expectations
# match that correct, self-consistent behaviour (cf. the "$150 -> 150 dollars"
# fixture, which also keeps the number as digits).
fixtures = [
    ("MRN 004829",                    "M R N zero zero four, eight two nine"),
    ("Your appointment is on 03/03.", "Your appointment is on March 3rd."),
    ("Take metoprolol 25mg daily.",   "Take meh-TOH-pro-lol 25 milligrams daily."),
    ("At 9:00 AM tomorrow.",          "At nine AM tomorrow."),
    ("Your balance is $150.",         "Your balance is 150 dollars."),
    ("Dr. Patel will see you.",       "Doctor Patel will see you."),
]

print("=" * 60)
print("PRONUNCIATION NORMALISATION — BEFORE vs AFTER")
print("=" * 60)

all_passed = True
for raw, expected in fixtures:
    result = normalize_for_speech(raw)
    status = "✅ PASS" if expected.lower() in result.lower() else "⚠️  CHECK"
    if status != "✅ PASS":
        all_passed = False
    print(f"\n{status}")
    print(f"  RAW:      {raw}")
    print(f"  NORMALISED: {result}")

print("\n" + "=" * 60)
print("All passed!" if all_passed else "Some need checking — review above.")
print("=" * 60)
sys.exit(0 if all_passed else 1)