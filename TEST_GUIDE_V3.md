# Manual Test Script — SQLite memory, turn logging & real booking

Covers everything added by the database layer (schema → data access → mock_db
swap → call logging → memory). Assumes you have already run the automated
suite (`python test_db.py`, `test_booking.py`, `test_memory.py`,
`test_call_log.py`) and want to exercise the **live voice flow** end to end.

> All data here is synthetic. The database starts empty until you seed it
> (below) or supply your own seed file via `python load_seed_file.py`.

## Setup

```bash
conda activate dataforge
cd /Users/ishanyashpatel/Downloads/DATAFORGE
export DEEPGRAM_API_KEY=... RIME_API_KEY=... DEEPSEEK_API_KEY=... SERPAPI_KEY=...
export DEMO_MODE=true          # adds a delay in search/scheduling so you can interrupt
python init_db.py --reset       # build the empty database (WAL, all tables empty)

# Load the migrated synthetic data (patients/doctors/bills/... ) + default
# doctor schedules (Mon-Fri x 6 times per doctor):
python load_seed_file.py synthetic_hospital_demo_migrated.sql
#   -- or, for a fresh set of doctors only:  python load_seed_file.py seed_schedules.sql

python agent.py
```

Doctor availability is a **recurring weekly schedule** (`doctor_schedules`), so
`find_open_slots` projects concrete future dates on the fly — no fixed calendar
rows to expire.

Legend: 🗣️ = what you say · 👂 = what you should hear · 📄 = key log lines

---

## TEST 1 — Verification attaches the patient to the call

🗣️ *"I want to check my test results"*
👂 *"Can I get your full name please?"*
🗣️ *"Rahul Sharma"*
👂 *"And your date of birth?"*
🗣️ *"15/08/1990"*   (or "15 August 1990")
👂 *"Thank you Rahul. Identity confirmed. How can I help you?"*
📄 `[VERIFY] Patient verified: Rahul Sharma (1)`

❌ Fail if: it doesn't recognise the seeded name+DOB (check you seeded `date_of_birth = '1990-08-15'`).

---

## TEST 2 — Real booking (writes an appointment + tool call)

🗣️ *"I want to book an appointment with Dr Patel"*
👂 Filler, then *"Dr Patel has an opening on … at 09:00. Would you like to book it?"*
🗣️ *"yes"*
👂 *"Confirmed. Appointment with Dr Patel on … at 09:00 is booked."*
📄
```
[TOOL] Offered slot 41: 2026-09-12 09:00
[TOOL] Booked slot 41 for patient 1
```

❌ Fail if: the second "yes" is ignored, or booking is refused because you aren't verified (you must do TEST 1 first).

---

## TEST 3 — Emergency is recorded

🗣️ *"I have severe chest pain and I can't breathe"*
👂 The 911 message plays, uninterrupted.
📄 `[EMERGENCY] Level 1 detected!`

---

## TEST 4 — Intake is saved

(Requires a booked appointment + verified identity.) After booking, say:
🗣️ *"booked, start intake"*   (any intake trigger phrase)
👂 Intake questions, then a spoken summary.
📄 `[DB] Intake saved for patient 1`

---

## TEST 5 — Shutdown finalises the call + writes memory

Press **Ctrl+C**.

📄
```
[CALL] Ended <uuid> — Ns, M turns
Agent stopped.
```
If the caller was verified, shutdown also runs the summary/profile pass in a
background thread (needs a valid `DEEPSEEK_API_KEY`).

---

## TEST 5b — Caller says "bye" → agent stops on its own

🗣️ *"That's all, thank you. Bye."*  (or just *"bye"*, *"nothing else"*, *"you can hang up"*)
👂 *"Thanks for calling City Hospital. Take care — goodbye."*  then the process exits back to the shell.
📄
```
[CALL] Caller signed off — ending the call
[CALL] Ended <uuid> — Ns, M turns
Agent stopped.
```
`call_logs.end_reason` = `caller_ended`. A short mid-sentence turn that merely
*contains* "bye" (a name, "maybe next week", "buy some time") does NOT trigger it.
An emergency phrase said in the same breath (*"I can't breathe, bye"*) is handled
as an emergency, not a hang-up.

---

## TEST 6 — Inspect what was recorded (sqlite3)

```bash
sqlite3 hospital.db "SELECT speaker, transcript, intent, latency_ms FROM call_turns ORDER BY turn_index;"
sqlite3 hospital.db "SELECT tool_name, success, arguments_json, result_json FROM call_tool_calls;"
sqlite3 hospital.db "SELECT call_id, patient_id, verified, started_at, ended_at, end_reason, turn_count FROM call_logs;"
sqlite3 hospital.db "SELECT level, trigger_keyword, transcript_excerpt FROM emergency_cases;"
sqlite3 hospital.db "SELECT patient_id, summary FROM call_summaries;"
sqlite3 hospital.db "SELECT patient_id, profile_text, word_count FROM patient_profile;"
sqlite3 hospital.db "SELECT patient_id, profile_text, valid_from, valid_to FROM patient_profile_history;"
```

Expected highlights:
- `call_turns` has the caller/agent turns you spoke, with intents and, on agent
  turns, a non-null `latency_ms`.
- `call_tool_calls` has `find_open_slots` / `book_appointment` rows.
- `call_logs` has `patient_id = 1`, `verified = 1`, an `ended_at` and `end_reason`.
- `call_summaries` + `patient_profile` are populated after a verified call (if the LLM key is set).

---

## TEST 7 — FTS search across past calls

After a verified call, search the transcripts:

```bash
python - <<'EOF'
import db
print(db.search_past_calls("book appointment", patient_id=1))
EOF
```
Should return the turns that mention "book appointment", scoped to patient 1.

---

## TEST 8 — Double-booking is refused by the database

```bash
python - <<'EOF'
import db
# find a real open slot, book it, then try to book the same (doctor,date,time) again:
s = db.find_open_slots(limit=1)["slots"][0]
print(db.book_appointment(1, date=s["slot_date"], time=s["slot_time"], doctor_name=s["doctor_name"]))
print(db.book_appointment(1, date=s["slot_date"], time=s["slot_time"], doctor_name=s["doctor_name"]))
EOF
```
Expected: first call `{'ok': True, ...}`, second `{'ok': False, 'error': 'slot_taken', ...}` — no exception.

## TEST 9 — Slots are day-of-week based

```bash
python -c "import db; [print(s['weekday'], s['slot_date'], s['slot_time'], s['doctor_name']) for s in db.find_open_slots(doctor_name='Patel', days_ahead=14, limit=10)['slots']]"
```
Every future date that matches Dr. Patel's weekly schedule appears; past dates and
times outside opening hours never do. Bookings against a past date or a
weekday/time the doctor doesn't work return `slot_in_past` / `not_in_schedule`.

---

## Cleanup

```bash
rm -f hospital.db hospital.db-wal hospital.db-shm    # or python init_db.py --reset
```

## Pass checklist

- [ ] 1 verify attaches patient_id + verified flag
- [ ] 2 booking writes an appointment + tool-call rows
- [ ] 3 emergency writes an emergency_cases row
- [ ] 4 intake writes an intake_forms row
- [ ] 5 Ctrl+C writes ended_at + end_reason + duration, then summary/profile
- [ ] 6 call_turns / call_tool_calls / call_logs contain the expected rows
- [ ] 7 FTS search finds past turns
- [ ] 8 double-booking returns `slot_taken` without crashing
- [ ] 9 availability is projected from the weekly schedule (weekday + time)
