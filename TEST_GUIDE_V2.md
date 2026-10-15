# Manual Test Script — greeting / filler / silence-watchdog changes

Covers everything added in the last two rounds, plus regression checks on
the flows that already worked.

## Setup

```bash
conda activate dataforge
export DEEPGRAM_API_KEY=...  RIME_API_KEY=...  DEEPSEEK_API_KEY=...  SERPAPI_KEY=...
export DEMO_MODE=true          # adds a 2-3s delay in search/scheduling so you can test interrupts
export SILENCE_PROMPT_AFTER_S=12   # (default) shorten to 6 if you don't want to wait
python check_audio_devices.py  # confirm input = device 1, output = device 2
python agent.py
```

Room must be quiet during the 1.5s calibration line. Speak clearly, then
pause ~1.5s so the VAD closes the segment.

Legend: 🗣️ = what you say · 👂 = what you should hear · 📄 = key log lines

---

## TEST 1 — Opening greeting

1. Start `agent.py`, wait for `Listening — speak now.`
2. Stay silent.

👂 Agent speaks once: *"Hi, thanks for calling City Hospital. How can I help you today?"*
📄
```
[NORM] "Hi, thanks for calling City Hospital. How can I help you today?"
Agent started. Speak to begin. Ctrl+C to stop.
```
❌ Fail if: nothing is spoken, or it repeats.

---

## TEST 2 — Barge-in over the greeting

1. Restart. While the greeting is still playing:
🗣️ "Hello, I need some help"

👂 Greeting cuts off immediately, then (after a filler) an answer.
📄
```
[INTERRUPT] User spoke — stopping Rime
[TOKEN] New generation: 1
[VAD] Speech START
```
❌ Fail if: greeting plays to the end before reacting.

---

## TEST 3 — Normal question, SEARCH filler (order check)

🗣️ "Who is the prime minister of the United Kingdom?"

👂 Order, no overlap: **filler** → short gap → **answer**.
Filler is one of: *"Let me look that up for you." / "Searching for that
now." / "Give me a moment, I'll find that." / "On it, searching the web."*
📄
```
[STT]  "Who is the prime minister of the United Kingdom?"
[FILLER] "Searching for that now."
[NORM] "Searching for that now."          <- filler plays FULLY first
[SEARCH] Searching: "..."
[LLM]  Full: "..."
[RIME] Speaking answer...
```
❌ Fail if: answer audio starts before the filler finishes, or they overlap.

---

## TEST 4 — Scheduling WITH a doctor name → doctor-specific filler

🗣️ "I want to book an appointment with Dr. Patel"

👂 Filler is exactly: *"Let me check Dr. Patel's calendar for you."*
(spoken as "Doctor Patel"). Then the availability answer.
📄
```
[FILLER] "Let me check Dr. Patel's calendar for you."
[TOOL] Checking slots for Dr. Patel...
[LLM]  Full: "Dr. Patel has an opening at ..."
```
Try also: `Dr. Rao`, `Dr. Singh`, `Dr. Mehta` — filler name should match.

---

## TEST 5 — Scheduling WITHOUT a doctor name → generic scheduling filler

🗣️ "Can I book an appointment for tomorrow?"

👂 Filler is one of: *"Let me pull up the schedule for you." / "One moment
while I check the calendar." / "Let me look at what's available." /
"Checking the appointment slots now."*
📄 `[FILLER] "Let me look at what's available."`
❌ Fail if: it says a doctor name, or uses a "searching the web" line.

---

## TEST 6 — Plain question → THINKING filler

🗣️ "Can you explain what a referral is?"

👂 Filler is one of: *"Let me think about that." / "One moment." / "Give me
a second." / "Sure, let me check."* Then the answer.
📄 `[FILLER] "Let me think about that."`

---

## TEST 7 — Interrupt DURING the filler

1. 🗣️ "Who is the CEO of Google?"
2. As soon as you hear the filler start, talk over it:
   🗣️ "Actually, who is the CEO of Microsoft?"

👂 Filler stops mid-word. New turn plays its OWN filler, then the Microsoft answer.
📄
```
[FILLER] "Let me look that up for you."
[TOKEN] New generation: N
[FENCE] Interrupted during filler — turn discarded
...
[STT]  "Actually, who is the CEO of Microsoft?"
[FILLER] "Searching for that now."      <- fresh filler for the new turn
[LLM]  Full: "...Microsoft..."
```
❌ Fail if: the new turn skips straight to the answer with no filler.

---

## TEST 8 — Interrupt DURING processing (needs DEMO_MODE=true)

1. 🗣️ "Book an appointment with Dr. Rao"
2. After the filler finishes, during the `Demo delay 2s` window:
   🗣️ "Stop, make it Dr. Singh instead"

👂 Processing is abandoned; new turn plays a filler then the Dr. Singh answer.
📄
```
[TOOL] Demo delay 2s — interrupt me now!
[TOKEN] New generation: N
[FENCE] Availability check cancelled — interrupted
...
[STT]  "Stop, make it Dr. Singh instead"
[FILLER] "Let me check Dr. Singh's calendar for you."
```

---

## TEST 9 — Closing turn → NO filler

After any answer:
🗣️ "That's all, thank you. Bye for now"

👂 Agent replies with a single short sign-off (*"Bye, take care!"* or
similar) — **no filler in front of it**.
📄
```
[STT]  "That's all, thank you. Bye for now"
[FILLER] Skipped — caller is signing off
[LLM]  Full: "Bye for now, take care!"
[RIME] Speaking answer...
```
❌ Fail if: you hear "One moment." / "Let me think about that." before the goodbye.

Other closing phrases to spot-check: "goodbye", "nothing else", "that will
be all", "see you".

---

## TEST 10 — Silence watchdog fires

1. Get through one normal turn so the agent has spoken.
2. Say **nothing**. Start counting.

👂 At ~12s: *"Sorry, are you still there?"*
📄
```
[WATCHDOG] 12s of silence — loosening noise gate to 2.0dB
[WATCHDOG] Checking the line: "Sorry, are you still there?"
```
3. Keep silent another ~12s.
👂 *"I can't hear you — are you still on the line?"*
📄 `[WATCHDOG] Checking the line: "I can't hear you — are you still on the line?"`
4. Keep silent longer.
👂 Nothing more — it stops after 2 prompts.
❌ Fail if: it keeps prompting forever, or fires while the agent is still talking.

---

## TEST 11 — Watchdog resets after you respond

1. Trigger at least the first watchdog prompt (Test 10).
2. After it, 🗣️ "Sorry, I'm here — what time does the clinic open?"

👂 Normal turn (filler → answer).
📄
```
[WATCHDOG] Caller responded — noise gate back to 4.0dB
```
3. Go silent again → the 12s countdown and prompt #1 should start over from scratch.
❌ Fail if: the log still shows `need 2.0dB` on the `[GATE]` lines after you responded.

---

## TEST 12 — Softer speech is caught after the gate loosens (the real point)

1. Trigger the first watchdog prompt (gate now at 2.0 dB).
2. Speak at a **normal-but-not-loud** volume: 🗣️ "Yes I'm still here"

👂 It should register and process, where before the loosening the same
volume may have been rejected.
📄 `[GATE]` rejections (if any) now read `need 2.0dB`; a `[VAD] Speech START` follows.

---

## TEST 13 — Emergency still exclusive (regression)

🗣️ "I'm having severe chest pain and I can't breathe"

👂 Emergency message plays start to finish. **No filler.** Cannot be interrupted.
📄
```
[EMERGENCY] Level 1 detected!
[FILLER]  <-- must NOT appear
[EMERGENCY] Speaking response...
[EMERGENCY] Done speaking.
```
Then try talking over it — it should ignore you until done.

---

## TEST 14 — Verification flow (regression, no filler on prompts)

🗣️ "I want to check my test results"
👂 *"Can I get your full name please?"* — no filler.
🗣️ "Rahul Sharma"
👂 *"And your date of birth?..."*
🗣️ "15/08/1990"
👂 *"Thank you Rahul. Identity confirmed. How can I help you?"*
📄 `[VERIFY] Verified: Rahul Sharma`

---

## TEST 15 — Ctrl+C shutdown (regression)

Press Ctrl+C at any idle moment.
📄
```
Stopping — waiting for audio threads to finish...
Agent stopped.
```
❌ Fail if: segfault, traceback, or hang > 2s.

---

## Pass checklist

- [ ] 1  greeting plays once on startup
- [ ] 2  greeting is interruptible
- [ ] 3  order is always filler → answer, never overlapping
- [ ] 4  doctor-named scheduling → doctor-specific filler
- [ ] 5  no-doctor scheduling → generic scheduling filler
- [ ] 6  plain question → thinking filler
- [ ] 7  interrupt during filler → new turn still gets its own filler
- [ ] 8  interrupt during processing → clean recovery + filler
- [ ] 9  closing turn → filler skipped
- [ ] 10 watchdog prompts at ~12s, then ~24s, then stops
- [ ] 11 watchdog + gate reset once caller responds
- [ ] 12 loosened gate catches softer speech
- [ ] 13 emergency: no filler, not interruptible
- [ ] 14 verify prompts have no filler
- [ ] 15 Ctrl+C exits cleanly
