# ── Pre-visit intake flow ─────────────────
# Collects symptoms, allergies, insurance
# before a doctor's appointment

INTAKE_QUESTIONS = [
    "What is the main reason for your visit today?",
    "Are you experiencing any pain? If yes, on a scale of 1 to 10, how severe?",
    "Do you have any known allergies to medications?",
    "Are you currently taking any medications?",
    "Do you have your insurance ID handy? If yes, please say it now, or say skip.",
]

# Stores collected intake data
intake_state = {
    "active"   : False,
    "step"     : 0,
    "patient"  : None,
    "answers"  : {}
}

INTAKE_KEYS = [
    "reason_for_visit",
    "pain_level",
    "allergies",
    "current_medications",
    "insurance_id"
]

def start_intake(patient_name):
    """Begin the pre-visit intake flow."""
    intake_state["active"]  = True
    intake_state["step"]    = 0
    intake_state["patient"] = patient_name
    intake_state["answers"] = {}
    print(f"  [INTAKE] Starting intake for {patient_name}")
    return (
        f"Great, let me collect some information before "
        f"your appointment. " + INTAKE_QUESTIONS[0]
    )

def handle_intake_step(transcript):
    """
    Called when intake is active.
    Returns (done, summary, next_question)
    done=True when all questions answered.
    """
    step = intake_state["step"]

    # Save this answer
    key = INTAKE_KEYS[step]
    intake_state["answers"][key] = transcript.strip()
    print(f"  [INTAKE] Q{step+1} answered: {key} = '{transcript.strip()}'")

    # Move to next step
    intake_state["step"] += 1
    next_step = intake_state["step"]

    if next_step < len(INTAKE_QUESTIONS):
        # More questions to ask
        return False, None, INTAKE_QUESTIONS[next_step]
    else:
        # All done — summarise
        intake_state["active"] = False
        answers = intake_state["answers"]
        summary = (
            f"Thank you. I have noted your visit reason as "
            f"{answers.get('reason_for_visit','not provided')}, "
            f"allergies as {answers.get('allergies','none mentioned')}, "
            f"and current medications as "
            f"{answers.get('current_medications','none mentioned')}. "
            f"Your doctor will review this before your appointment."
        )
        print(f"  [INTAKE] Complete. Summary: {answers}")
        return True, summary, None

def needs_intake(transcript):
    """Trigger intake after booking confirmation."""
    keywords = [
        "confirmed", "booked", "appointment confirmed",
        "start intake", "pre visit", "before my appointment"
    ]
    t = transcript.lower()
    return any(kw in t for kw in keywords)

def get_intake_data():
    """Returns collected intake answers."""
    return intake_state["answers"]