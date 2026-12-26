import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from intake import start_intake, handle_intake_step, intake_state  # noqa: E402

print("=" * 55)
print("PRE-VISIT INTAKE FLOW TEST")
print("=" * 55)

# Simulate the full conversation
prompt = start_intake("Rahul Sharma")
print(f"\nAgent: {prompt}")

# Simulate patient answers
mock_answers = [
    "I have been having headaches for three days",
    "About a six out of ten",
    "I am allergic to penicillin",
    "I take metformin twenty five milligrams daily",
    "Skip"
]

for answer in mock_answers:
    print(f"Patient: {answer}")
    done, summary, next_q = handle_intake_step(answer)
    if done:
        print(f"\nAgent: {summary}")
        print(f"\n✅ Intake complete!")
        print(f"Collected data: {intake_state['answers']}")
        break
    else:
        print(f"Agent: {next_q}")