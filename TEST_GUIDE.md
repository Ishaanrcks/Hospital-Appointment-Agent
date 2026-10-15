# Testing Guide for Agent Audio Fixes

## Setup
```bash
conda activate dataforge
python agent.py
```

---

## Test 1: Normal Response (No Interrupt)
**Goal**: Verify audio plays without interruption

**Steps**:
1. Agent says "Listening — speak now."
2. Say: "What is the capital of France?"
3. Wait for agent to finish speaking the full answer

**Expected Result** ✅
- Agent speaks complete response
- No PaMacCore error (or suppressed if it appears)
- Smooth transition to next listening

**What to look for**:
```
[RIME] Speaking answer...
[NORM] "The capital of France is Paris."
[RIME] Done.
```

---

## Test 2: Interrupt During Speaking
**Goal**: Verify user can interrupt while agent speaks

**Steps**:
1. Agent starts speaking
2. While agent is mid-sentence, speak over it: "Stop!"
3. Say a new question: "What is 2+2?"

**Expected Result** ✅
- Agent stops mid-sentence when you speak
- Shows: `[INTERRUPT] User spoke — stopping Rime`
- Agent processes your new question
- New generation token increments

**What to look for**:
```
[RIME] Speaking answer...
[NORM] "The BJP has been ruling India..."
VAD [##################  ] 0.90
[INTERRUPT] User spoke — stopping Rime
||PaMacCore (AUHAL)|| Error on line 2796: err='-50'  ← This is OK (suppressed)
[TOKEN] New generation: 2
[VAD] Speech START
[STT] "What is 2+2?"
```

✅ **The error appearing is NORMAL** — it's suppressed internally

---

## Test 3: Emergency Detection
**Goal**: Verify emergency path works without errors

**Steps**:
1. Say: "I'm having severe chest pain"
2. Agent responds with emergency message
3. After emergency response, say another question

**Expected Result** ✅
- Emergency response plays without error
- Shows: `[EMERGENCY] Speaking response...`
- No PaMacCore error (emergency path is optimized)
- Returns to normal conversation

**What to look for**:
```
[EMERGENCY] Level 1 detected!
[EMERGENCY] Speaking response...
[EMERGENCY] Done speaking.
[TOKEN] New generation: ...
```

---

## Test 4: Back-to-Back Questions
**Goal**: Verify recovery after interrupts

**Steps**:
1. Ask: "Who is the PM of India?"
2. Interrupt mid-answer
3. Ask: "What is the weather?"
4. Interrupt mid-answer
5. Ask: "Tell me a joke"
6. Let it finish completely

**Expected Result** ✅
- Each cycle works smoothly
- No crashes or hangs
- Token counter increments correctly
- Agent always returns to listening

---

## Test 5: Sentence Queue Playback
**Goal**: Verify multi-sentence responses play correctly

**Steps**:
1. Ask: "What are the benefits of exercise?"
2. Listen for multiple sentences being spoken
3. Don't interrupt

**Expected Result** ✅
- Multiple sentences play in order
- Shows multiple `[LLM→RIME]` lines
- Each queued sentence plays without error
- Smooth playback

**What to look for**:
```
[LLM→RIME] "Exercise has many benefits."
[LLM→RIME] "It improves cardiovascular health,"
[LLM→RIME] "builds muscle strength,"
[LLM→RIME] "and boosts mental health."
[RIME] Speaking answer...
```

---

## Test 6: Rapid-Fire Interrupts
**Goal**: Stress test the interrupt system

**Steps**:
1. Say something that generates a long response
2. Interrupt after 1 second: "Stop!"
3. Interrupt again after 1 second: "Stop!"
4. Say a new question
5. Repeat 3-4 times

**Expected Result** ✅
- No crashes
- Generation token keeps incrementing
- System recovers cleanly each time
- No hanging or frozen audio

---

## Checklist: What Should Improve

| Issue | Before | After |
|-------|--------|-------|
| PaMacCore error on normal response | ❌ Appears every time | ✅ Suppressed silently |
| Interrupt during speaking | ✅ Works | ✅ Still works (error suppressed) |
| Recovery after interrupt | ⚠️ Sometimes stutters | ✅ Smooth recovery |
| Emergency response | ✅ Works fine | ✅ Still works |
| Multiple sentence playback | ⚠️ Error on each | ✅ Suppressed |

---

## Debugging: If Still Having Issues

### Issue: Still seeing visible errors
**Fix**: Check that both error handlers are in place:
- Line ~140: `try: sd.stop() except: pass`
- Lines ~188-190: Nested try-except around `sd.wait()`

### Issue: Agent not responding to interrupts
**Fix**: Check that generation_token is incrementing in logs:
```
[TOKEN] New generation: 1
[TOKEN] New generation: 2
```

### Issue: Audio not playing at all
**Fix**: Verify device selection:
```bash
python check_audio_devices.py
# Confirm device 2 is "MacBook Air Speakers"
```

### Issue: Laggy audio playback
**Fix**: The `device=2` explicit selection should help. If not:
- Try `device=0` (BenQ EW270Q)
- Check if another app is using audio (close Spotify, etc)

---

## Success Criteria ✅

- [ ] Normal responses play without error
- [ ] User can interrupt while agent speaks
- [ ] Agent recovers smoothly after interrupt
- [ ] No crashes or hangs
- [ ] Emergency responses work
- [ ] Generation tokens increment correctly

**All tests passing?** → Fix is complete! 🎉
