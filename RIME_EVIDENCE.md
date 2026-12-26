# Rime hackathon evidence

Everything below was produced by running the committed code (`python run_tests.py`
passes all test files with no microphone, API keys, or network). **What is NOT
claimed:** nothing here was listened to, no live Rime / Deepgram / DeepSeek call was
made, and the sounddevice playback loop was not exercised (it needs audio hardware).

## Full-duplex: interrupt mid-work, change the request  (`python tests/test_full_duplex.py`)

Scenario: the caller says "yes" to a 2:30 booking; the write step is held for 2.0 s
(`DEMO_TOOL_DELAY_S`, test-only, off by default); the caller barges in at +400 ms and
changes the request to 3:30. Measured on the run that produced this file:

```
timings: barge-in at +400 ms; run_agent returned 11 ms later (0.41s total vs the 2.0s the write would have taken)
```

| Claim | Result |
|---|---|
| (a) in-flight turn bails on the interrupt token | pass - returned as `interrupted` right after the bump |
| (b) the pre-change 2:30 write never commits; stale answer never spoken | pass - DB empty until the corrected booking |
| (c) final answer reflects the changed request | pass - DB holds only the 3:30 booking |

Mutation check: with the fence removed, the 2:30 booking commits and (b)/(c) fail.

## Pronunciation before/after  (`python evidence/render_pronunciation.py`)

Text sent to Rime before vs after `normalize_for_speech` (real output). Run with
`RIME_API_KEY` to also render `NN_raw.wav` / `NN_normalized.wav`. **Audio was not
rendered or listened to for this file**; the script is tested against a mocked Rime.

1. before: `Your MRN is 004829. Dr. Mehta prescribed 25mg metoprolol. Balance $150, appointment Nov 6 at 2:30 PM.`  
   after: `Your MRN is 004829. Doctor Mehta prescribed 25 milligrams meh-TOH-pro-lol. Balance 150 dollars, appointment Nov 6 at two 30 PM.`

2. before: `Your appointment is on 03/03 at 9:00 AM with Dr. Patel.`  
   after: `Your appointment is on March 3rd at nine AM with Doctor Patel.`

3. before: `Take lisinopril 10mg and amlodipine 5mg every morning.`  
   after: `Take ly-SIN-oh-pril 10 milligrams and am-LOH-dih-peen 5 milligrams every morning.`

4. before: `Please take 500 mg of paracetamol and 250 mg of amoxicillin after meals.`  
   after: `Please take 500 milligrams of para-SEET-a-mol and 250 milligrams of ah-mox-ih-SIL-in after meals.`

5. before: `Your outstanding balance is $1250 and your reference number is APT-00042.`  
   after: `Your outstanding balance is 1250 dollars and your reference number is APT-00042.`

6. before: `Dr. Rao will see you at 11:30 AM. Your MRN 007731 is on file.`  
   after: `Doctor Rao will see you at eleven 30 AM. Your M R N zero zero seven, seven three one is on file.`

**Honest limits of the normaliser** (visible above): `MRN` is only rewritten when the
digits directly follow it ("MRN 007731" yes, "MRN is 004829" no); "Nov 6" is untouched;
times become "two 30 PM"; dosage digits stay digits ("25 milligrams").

## What the caller actually heard  (`python inspect_call.py <call_id>`)

Built from the database only (sample from a synthetic call):

```
========================================================================
CALL demo-call
  patient : (not identified)   verified: no
  started : 2026-10-14 19:27:47   ended: (still open)   end_reason: -
========================================================================
2026-10-14 19:27:47  #0   AGENT   [greeting]
      Hi, thanks for calling City Hospital. How can I help you today?
2026-10-14 19:27:48  #1   CALLER
      I want to book Dr. Mehta
2026-10-14 19:27:49        TOOL   find_open_slots [ok, 22 ms]
2026-10-14 19:27:50  #2   AGENT   [spoken filler]  (TTFB 380 ms)
      Let me check Dr. Mehta's calendar for you.
2026-10-14 19:27:51  #3   AGENT   [INTERRUPTED - generated in full, only partly heard]  (TTFB 380 ms)
      Dr. Mehta has Thursday at two thirty, Friday at ten, or Monday at eleven.
      -> cut off by caller turn #4: "Thursday works"
2026-10-14 19:27:52  #4   CALLER  [barged in over the agent]
      Thursday works
2026-10-14 19:27:53  #5   AGENT   (TTFB 900 ms)
      Shall I book Dr. Mehta on Thursday at 2:30 PM?
------------------------------------------------------------------------
SUMMARY  turns=6  agent_turns=4  interrupted_agent_turns=1  tool_calls=1 (failed 0)  emergencies=0
         TTFB ms: min=380  mean=553  max=900  (n=3)
```

The database stores whether an agent line was interrupted, not how far playback got,
so the report shows the full generated text and the caller turn that cut it off.
Timestamps have 1-second resolution, so tool calls are placed approximately.

## Known limitations
- Hindi (`ENABLE_MULTILINGUAL=true`): numbers/dates are not normalised; canned English
  lines stay English; Roman-script Hinglish detection is a keyword heuristic; the Hindi
  voice (`nadi`) and Devanagari output were not verified by ear.
- Slow speech uses Coda's `timeScaleFactor` (the documented control). The feature guide's
  `speedAlpha` runs the opposite way on Coda, so it is never sent.
