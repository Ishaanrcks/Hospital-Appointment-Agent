# Feature: Max-call-duration safety cap + context-aware wrap-up warning

## What it does

Every call now has a hard time limit so a stuck caller, a chatty one, or a
bug can never hold the line open indefinitely (and, on a real phone
deployment, run up telephony cost without bound).

- **Hard cutoff — `MAX_CALL_DURATION_S`** (default `900`s / 15 min). When a
  call reaches this age, the watchdog ends it deterministically: it speaks a
  fixed goodbye line and calls `_end_the_call(end_reason="max_duration_reached")`,
  the same shutdown path used for a normal sign-off. This check is a plain
  `time.time()` comparison — it does **not** depend on the LLM being up, so
  the safety cap still fires even if DeepSeek is down.

- **Wrap-up warning — `MAX_CALL_WARNING_S`** (default `150`s / 2–3 min lead
  time). Once the call has `MAX_CALL_DURATION_S - MAX_CALL_WARNING_S`
  seconds elapsed, the watchdog fires *once* (`max_duration_warned` latch)
  and speaks a heads-up line so the caller isn't cut off with no notice.

- **The warning line itself is LLM-generated and context-aware.**
  `_generate_wrapup_warning()` sends the last 10 turns of the real
  conversation to DeepSeek and asks for one short spoken sentence — e.g. if
  the caller is mid-way through booking, it nudges them to finish that
  specifically, rather than a generic "please wrap up." It runs on its own
  background thread (`_speak_wrapup_warning`) so a slow LLM call never
  delays the watchdog's other checks (silence prompts, the hard cutoff
  itself).

- **Safe fallback.** If the LLM call fails for any reason (timeout, bad key,
  empty response), `_generate_wrapup_warning()` catches the exception, logs
  `[WATCHDOG] Could not generate a context-aware wrap-up line: <err>`, and
  returns `None` — the caller (`_speak_wrapup_warning`) falls back to a
  fixed generic line (`_GENERIC_WRAPUP_WARNING`) instead of the call going
  silent.

**Design decision:** the hard cutoff is deterministic/timer-based on
purpose, not "ask the LLM if we're done." A safety cap exists to bound
worst-case call length even when something (including the LLM) is
misbehaving — making the cutoff itself depend on an LLM call would
reintroduce the exact single point of failure the cap is meant to guard
against. Only the *wording* of the warning is LLM-driven; whether/when the
call ends is not.

Relevant code: `agent.py` — `MAX_CALL_DURATION_S`, `MAX_CALL_WARNING_S`,
`_generate_wrapup_warning`, `_speak_wrapup_warning`, `_GENERIC_WRAPUP_WARNING`,
and the watchdog loop block that calls them.

---

# Manual test script

The real defaults (15 min call / 2.5 min warning) are too slow to sit
through by hand, so override them down to seconds for testing. Everything
else (Deepgram/Rime/DeepSeek keys, DB) is the normal setup from
`TEST_GUIDE_V3.md`.

## Setup

```bash
conda activate dataforge
cd /Users/ishanyashpatel/Downloads/DATAFORGE
export DEEPGRAM_API_KEY=... RIME_API_KEY=... DEEPSEEK_API_KEY=... SERPAPI_KEY=...

# shrink the timers so the whole test takes under a minute
export MAX_CALL_DURATION_S=40
export MAX_CALL_WARNING_S=25   # warning fires at 15s elapsed, cutoff at 40s

python agent.py
```

Legend: 🗣️ = what you say · 👂 = what you should hear · 📄 = key log lines

---

## TEST A — Warning line is context-aware and fires once, well before cutoff

🗣️ Start a real interaction, e.g. *"I want to book an appointment with Dr
Patel"* and go through verification so there's a real booking-in-progress
conversation for the LLM to react to.

⏱️ Keep talking naturally (or leave the call idle between turns) until
~15 seconds of call time have elapsed.

👂 A single spoken heads-up line. If you're mid-booking, it should reference
that (e.g. "we're almost out of time — let's go ahead and confirm that
appointment") rather than a generic line.

📄
```
  [WATCHDOG] Approaching max call duration (25s left) — asking the LLM for a
  context-aware wrap-up line
```

❌ Fail if: the line fires more than once in the same call (the
`max_duration_warned` latch should prevent repeats), or it fires *after*
the hard cutoff instead of before.

---

## TEST B — Fallback to the generic line when the LLM is unavailable

```bash
export DEEPSEEK_API_KEY=invalid-key-for-this-test
python agent.py
```

🗣️ Say anything to start the call, then wait for the warning window.

👂 *"Just a heads up, we'll need to wrap up in a couple of minutes, so
please go ahead with your question."* (the fixed `_GENERIC_WRAPUP_WARNING`
line) — spoken, not silence.

📄
```
  [WATCHDOG] Could not generate a context-aware wrap-up line: <error>
```

❌ Fail if: the call goes silent instead of speaking the fallback line, or
the process crashes.

Restore your real key afterward:
```bash
export DEEPSEEK_API_KEY=...
```

---

## TEST C — Hard cutoff ends the call regardless

Continuing from TEST A (or a fresh call), let the call run past
`MAX_CALL_DURATION_S` (40s in this setup) without saying "bye" yourself.

👂 *"We've reached the time limit for this call, so I need to wrap up here.
Thanks for calling City Hospital — goodbye."* — then the process exits back
to the shell on its own (no Ctrl+C needed).

📄
```
  [CALL] Caller signed off — ending the call     <- NOT this line
```
should instead show:
```
  [CALL] Ended <uuid> — 40s, N turns
Agent stopped.
```

Then check the DB:
```bash
sqlite3 hospital.db "SELECT call_id, end_reason, duration_s FROM call_logs ORDER BY started_at DESC LIMIT 1;"
```
Expected: `end_reason = 'max_duration_reached'`.

❌ Fail if: the call keeps running past the cap, or `end_reason` is
anything else.

---

## TEST D — Cutoff still fires even if the LLM is completely down

Combine B + C: invalid `DEEPSEEK_API_KEY`, let the call run past
`MAX_CALL_DURATION_S`.

👂 The warning (generic fallback line) still plays around 15s, and the call
still hard-ends at 40s with the fixed goodbye line — proving the cutoff
itself never depends on the LLM being reachable.

❌ Fail if: the call never ends because something in the warning path threw
an uncaught exception and wedged the watchdog loop.

---

## Cleanup

```bash
unset MAX_CALL_DURATION_S MAX_CALL_WARNING_S
```

## Pass checklist

- [ ] A — warning line reflects real conversation context (not generic) and fires exactly once
- [ ] B — LLM failure logs a warning and still speaks the generic fallback line, no silence
- [ ] C — hard cutoff ends the call on its own, `end_reason = 'max_duration_reached'` in the DB
- [ ] D — hard cutoff still fires even when the LLM/warning path is broken

---
---

# Feature: Human escalation + insurance lookup + department info

## What it does

Three new tools close gaps flagged in the earlier architecture review
(`featues_impl.md`): callers had no way to reach a person, ask "is this
covered," or get a department's extension.

- **`escalate_to_human(reason, department_name="")`** — logs a request to
  speak with hospital staff instead of continuing with the voice agent.
  Writes a row to the new `escalations` table (status `pending`) and, if a
  department was named and resolved, returns its phone extension so the
  agent can hand the caller a direct number.
  - **This is not a live call transfer.** There's no telephony/PBX layer
    behind this demo — one mic, one process, one call. The tool logs the
    request for staff to follow up on and gives the caller a number to call
    themselves; the system prompt explicitly forbids the agent from saying
    "transferring you now."
  - Works even for an **unverified** caller on purpose — someone frustrated
    or confused shouldn't have to pass identity verification just to ask
    for a human. `patient_id` on the row is null in that case.
  - A department name that matches more than one department (e.g. "cardi"
    matching both "Cardiology" and "Cardiac ICU") is reported back as
    `ambiguous_department` rather than silently guessing one — the escalation
    still gets logged (with `department = null`), just without a resolved
    extension.
  - An unknown department, or none named at all, still logs cleanly — the
    escalation is never lost over a bad/missing department name.
  - Staff can work the queue with `SELECT * FROM v_pending_escalations;`
    (there's no staff UI yet — this is query-only for now).

- **`get_insurance_summary()`** (verified-only) — lists the caller's
  policies on file: provider, member ID, plan name, coverage dates, and a
  computed `active` flag (`coverage_start <= today <=` `coverage_end`, or no
  end date). It can only confirm a policy is on file and currently active —
  it does **not** know what procedures a plan covers (no claims-adjudication
  data exists in the schema), and the system prompt tells the agent to say
  so if asked something more specific than "do I have insurance."

- **`get_department_info(name="")`** — fuzzy name lookup against the
  `departments` table, returning floor + phone extension. Leave `name`
  blank to list every department. Public (no verification needed) — used
  standalone ("what's the extension for cardiology?") and internally by
  `escalate_to_human`.

Relevant code: `db.py` — `_resolve_department`, `get_department_info`,
`get_insurance_summary`, `escalate_to_human`; `graph.py` — the three tool
wrappers plus the `ESCALATION:` / `INSURANCE & DEPARTMENTS:` blocks in
`BASE_SYSTEM_PROMPT`; `schema.sql` — the `escalations` table and
`v_pending_escalations` view.

---

## Manual test script

Uses your normal seeded `hospital.db` (no timer overrides needed this
time) — same setup as `TEST_GUIDE_V3.md`.

```bash
conda activate dataforge
cd /Users/ishanyashpatel/Downloads/DATAFORGE
export DEEPGRAM_API_KEY=... RIME_API_KEY=... DEEPSEEK_API_KEY=... SERPAPI_KEY=...
python agent.py
```

Legend: 🗣️ = what you say · 👂 = what you should hear · 📄 = key log lines

---

### TEST E — Escalation with a resolved department

🗣️ *"I'm really frustrated, my bill still isn't right, I want to talk to
someone in billing."*

👂 The agent acknowledges the frustration, says it's noted this for staff
follow-up, and reads out billing's extension (from `departments` — check
yours with `sqlite3 hospital.db "SELECT name, phone_extension FROM
departments;"`). It should **not** say anything like "transferring you now"
or "connecting you" — only "you can reach them directly at extension ...".

📄 a `[TOOL]` line for `escalate_to_human`.

❌ Fail if: the agent claims to be transferring the call live, or the
extension it reads doesn't match the DB.

---

### TEST F — Escalation before verifying, no department named

Right at the start of the call, before giving your name/DOB:

🗣️ *"I don't want to deal with a bot, can I just talk to a real person?"*

👂 The agent logs the request and responds without first demanding
verification (it may still offer to verify you for other things, but the
escalation itself should go through unverified).

📄
```bash
sqlite3 hospital.db "SELECT escalation_id, call_id, patient_id, department_id, status FROM escalations ORDER BY created_at DESC LIMIT 1;"
```
Expected: a new row, `patient_id` is `NULL` (you never verified), `status = 'pending'`.

❌ Fail if: the agent insists on verifying you first, or no row appears.

---

### TEST G — Insurance summary (verified only)

🗣️ Verify your identity, then ask: *"Do I have insurance on file? Is it
active?"*

👂 A short answer naming the provider/plan and whether it's active.

🗣️ Follow up: *"Does it cover an MRI?"*

👂 The agent should say it can only confirm the policy is on file/active,
not what specific procedures are covered — not fabricate a coverage answer.

❌ Fail if: asked before verifying, the agent answers anyway instead of
asking you to verify first; or it invents specific procedure coverage.

---

### TEST H — Department lookup, standalone

🗣️ *"What floor is Orthopaedics on, and what's the extension?"*

👂 The agent reads back the floor + extension for that department.

❌ Fail if: it can't find a department that exists in `departments`, or
invents details not in the DB.

> Ambiguous-department handling (a name matching more than one department)
> isn't reachable with the seeded department names in `hospital.db` — it's
> already covered directly by the automated suite: `python
> test_escalation.py` (`test_department_lookup_ambiguous_via_escalation`).

---

### Inspect what was recorded

```bash
sqlite3 hospital.db "SELECT * FROM v_pending_escalations;"
sqlite3 hospital.db "SELECT escalation_id, call_id, patient_id, department_id, reason, status, created_at FROM escalations ORDER BY created_at DESC LIMIT 5;"
sqlite3 hospital.db "SELECT patient_id, provider_id, member_id, plan_name, coverage_start, coverage_end FROM patient_insurance LIMIT 5;"
```

---

## Pass checklist

- [ ] E — escalation with a named department returns the real extension, no "transferring" language
- [ ] F — escalation works before/without verification, `patient_id` correctly null
- [ ] G — insurance summary requires verification, states active/inactive correctly, refuses to guess procedure-level coverage
- [ ] H — department lookup returns accurate floor/extension for a real department
- [ ] `python test_escalation.py` passes (covers ambiguous-department, unknown-department, missing-call_id, and expired-policy edge cases not easy to hit live)
