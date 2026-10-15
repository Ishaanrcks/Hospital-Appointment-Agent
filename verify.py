verified_patient = None

VERIFY_PROMPTS = [
    "Can I get your full name please?",
    "And your date of birth? Please say it as day, month, year.",
]

verify_state = {
    "active" : False,
    "name"   : None,
    "dob"    : None,
    "step"   : 0,
}

def needs_verification(transcript):
    keywords = [
        "my appointment", "my result", "my prescription",
        "my balance", "my record", "my test", "my lab",
        "reschedule my", "cancel my", "my doctor",
        "my mrn", "my history"
    ]
    t = transcript.lower()
    return any(kw in t for kw in keywords)

def start_verification():
    verify_state["active"] = True
    verify_state["step"]   = 1
    verify_state["name"]   = None
    verify_state["dob"]    = None
    return VERIFY_PROMPTS[0]

def handle_verify_step(transcript):
    from mock_db import verify_patient
    step = verify_state["step"]
    if step == 1:
        verify_state["name"] = transcript.strip()
        verify_state["step"] = 2
        return False, None, VERIFY_PROMPTS[1]
    if step == 2:
        verify_state["dob"] = transcript.strip()
        pid, data = verify_patient(
            verify_state["name"],
            verify_state["dob"]
        )
        verify_state["active"] = False
        if data:
            return True, data, None
        else:
            return True, None, (
                "I'm sorry, I couldn't verify your identity. "
                "Please call the front desk for assistance."
            )
    return True, None, None