import time

# ── Emergency keywords ────────────────────
# Grouped by severity — Level 1 is most critical
EMERGENCY_KEYWORDS = {
    1: [  # Immediately life threatening
        "chest pain", "cant breathe", "can't breathe",
        "not breathing", "heart attack", "stroke",
        "unconscious", "not responding", "choking",
        "severe bleeding", "overdose", "seizure",
        "fallen down", "fell down", "collapsed",
        # Hindi / Hinglish (Devanagari + Romanised). Added with Feature 8 so a Hindi
        # caller is never WORSE protected than an English one. A starting set only -
        # have a native speaker / clinician review and extend it.
        "सीने में दर्द", "छाती में दर्द", "seene mein dard", "seene me dard",
        "sine mein dard", "chhati mein dard", "chaati mein dard",
        "सांस नहीं", "साँस नहीं", "saans nahi", "sans nahi", "saans nahin",
        "दिल का दौरा", "dil ka daura", "बेहोश", "behosh", "होश नहीं", "hosh nahi",
        "दौरा पड़", "daura pad", "bahut khoon", "बहुत खून", "khoon beh", "खून बह",
        "ज़हर", "जहर", "zeher", "zehar",
    ],
    2: [  # Urgent but not immediately critical
        "severe pain", "high fever", "difficulty breathing",
        "allergic reaction", "vomiting blood", "head injury",
        "broken bone", "deep cut", "fainted",
        "तेज़ बुखार", "तेज बुखार", "tez bukhar", "bahut tez bukhar",
        "सांस लेने में तकलीफ", "saans lene mein takleef", "bahut dard", "बहुत दर्द",
        "उल्टी में खून", "ulti mein khoon", "सिर में चोट", "sir mein chot",
        "हड्डी टूट", "haddi toot",
    ]
}

# ── Emergency responses by level ──────────
EMERGENCY_RESPONSES = {
    1: (
        "This sounds like a medical emergency. "
        "Please call 112 immediately, or 102 for an ambulance, "
        "or have someone take you to the nearest emergency room "
        "right now. Do not wait."
    ),
    2: (
        "This sounds urgent. Please go to the emergency "
        "room, or call 112 or 102 for an ambulance if your "
        "condition worsens. "
        "Would you like me to connect you to a nurse?"
    )
}

# ── Emergency log ─────────────────────────
emergency_log = []

def check_emergency(transcript):
    """
    Returns (level, response) if emergency detected.
    Returns (0, None) if no emergency.
    Level 1 = life threatening, Level 2 = urgent.
    """
    text = transcript.lower()

    for level in [1, 2]:  # check level 1 first
        for keyword in EMERGENCY_KEYWORDS[level]:
            if keyword in text:
                # Log it
                entry = {
                    "time"      : time.strftime("%H:%M:%S"),
                    "transcript": transcript,
                    "keyword"   : keyword,
                    "level"     : level
                }
                emergency_log.append(entry)
                print(f"\n  [EMERGENCY] Level {level} detected!")
                print(f"  [EMERGENCY] Keyword: '{keyword}'")
                print(f"  [EMERGENCY] Transcript: '{transcript}'")
                return level, EMERGENCY_RESPONSES[level]

    return 0, None

def get_emergency_log():
    """Returns full emergency log for evidence."""
    return emergency_log