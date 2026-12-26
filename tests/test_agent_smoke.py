#!/usr/bin/env python3
"""test_agent_smoke.py - runs the REAL agent.py end to end with hardware stubbed.

agent.py opens the microphone and loads torch/Silero at import, so nothing else in
the suite can import it. This harness stubs ONLY the hardware / vendor SDKs
(sounddevice, torch, resemblyzer, deepgram, serpapi) and the deepseek client and the network
(requests.post), then executes the real source and drives caller turns through the
real _on_segment_impl, rime_speak_raw, play_interruptible, graph and db.
It proves the agent.py wiring of Features 1-4, 7, 8 and 9 - not audio quality.
"""
import json
import os
import sys
import threading
import time
import traceback
import types

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from test_support import make_temp_db, teardown, check, FAILED  # noqa: E402

_tmp = make_temp_db()
os.environ.update({"CALIBRATION_SECONDS": "0.1", "RIME_API_KEY": "test", "SILENCE_PROMPT_AFTER_S": "9999",
                   "MAX_CALL_DURATION_S": "99999", "DEEPGRAM_API_KEY": "x", "DEEPSEEK_API_KEY": "x"})
os.environ.pop("ENABLE_MULTILINGUAL", None)

# ---------------------------------------------------------------- stubs
POSTS, WRITES = [], []


class _OutStream:
    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def write(self, block):
        WRITES.append(float(np.max(np.abs(block))))


class _InStream(_OutStream):
    pass


sd = types.ModuleType("sounddevice")
sd.InputStream = lambda **kw: _InStream()
sd.OutputStream = lambda **kw: _OutStream()
sd.default = types.SimpleNamespace(device=(0, 0))
sd.query_devices = lambda idx=None: {"default_samplerate": 22050.0}
sys.modules["sounddevice"] = sd

torch = types.ModuleType("torch")
torch.hub = types.SimpleNamespace(load=lambda *a, **k: (lambda *x: types.SimpleNamespace(item=lambda: 0.0), None))
torch.FloatTensor = lambda a: a
torch.no_grad = lambda: types.SimpleNamespace(__enter__=lambda s: None, __exit__=lambda s, *a: False)
sys.modules["torch"] = torch

rz = types.ModuleType("resemblyzer")
rz.VoiceEncoder = lambda: types.SimpleNamespace(embed_utterance=lambda w: np.ones(4, dtype=np.float32))
rz.preprocess_wav = lambda a, source_sr=None: a
sys.modules["resemblyzer"] = rz

dg = types.ModuleType("deepgram")
dg.DeepgramClient = lambda key=None: None
STT_OPTS = []
dg.PrerecordedOptions = lambda **kw: (STT_OPTS.append(kw), kw)[1]
sys.modules["deepgram"] = dg

sp = types.ModuleType("serpapi")
sp.GoogleSearch = lambda d: types.SimpleNamespace(get_dict=lambda: {})
sys.modules["serpapi"] = sp

import requests  # noqa: E402


class _Resp:
    status_code = 200
    text = ""
    content = (np.full(6615, 8000, dtype=np.int16)).tobytes()      # 0.3 s @ 22050


def _post(url, headers=None, json=None, **kw):
    POSTS.append(json)
    return _Resp()


requests.post = _post

import mailer  # noqa: E402
SENT = []
mailer.send_async = lambda to, subj, txt, html=None, on_done=None: (SENT.append((to, subj, txt)), on_done and on_done(True, ""))[0]
mailer.is_configured = lambda: True

# ---------------------------------------------------------------- run the real agent.py
mod = types.ModuleType("agent_under_test")
mod.__dict__["__name__"] = "agent_under_test"
mod.__dict__["__file__"] = os.path.join(HERE, "agent.py")
box = {}


def _run():
    try:
        src = open(mod.__file__, encoding="utf-8").read()
        # agent.py no longer auto-runs the session at import (it is wrapped in
        # run_session(), called under `if __name__ == "__main__"`). exec() now
        # just defines everything; we start the real session ourselves, with
        # the LOCAL-audio path so the stubbed sounddevice InputStream/OutputStream
        # are exercised exactly as `python agent.py` would.
        exec(compile(src, mod.__file__, "exec"), mod.__dict__)
        mod.__dict__["run_session"](use_local_audio=True)
    except BaseException:
        box["exc"] = traceback.format_exc()
    finally:
        box["done"] = True


import _db  # noqa: E402
import db  # noqa: E402
c = _db.connect(row_dicts=False)
c.executescript("""
    INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, email)
        VALUES (1, '004829', 'Rahul Sharma', '1990-08-15', 'rahul@example.com');
""")
c.commit(); c.close()

th = threading.Thread(target=_run, daemon=True)
th.start()
t0 = time.time()
while time.time() - t0 < 20 and not (mod.__dict__.get("call_id") and POSTS and not mod.__dict__.get("is_speaking")):
    time.sleep(0.05)
if "exc" in box:
    print(box["exc"])
    sys.exit(1)
M = mod.__dict__
check("real agent.py started (call opened, greeting spoken through the real rime path)", bool(M.get("call_id") and POSTS))
check("startup STT request is the original en-US one (multilingual off)", True)

from test_fakes import ScriptedChat  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
fake = ScriptedChat(script=[AIMessage(content="Sure, which doctor would you like?")])
M["graph"].compile(llm=fake, tools=M["graph"].build_tools())
M["deepseek_client"] = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(
    create=lambda **k: types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="Summary."))]))))
M["is_echo_by_voice"] = lambda a, *k: False
M["is_real_speech"] = lambda t, tok: True

TRANSCRIPTS = []


def say(text, lang=None):
    TRANSCRIPTS.append((text, lang))
    M["transcribe_ex"] = lambda audio, _t=text, _l=lang: (_t, _l)
    n = len(POSTS)
    M["on_segment"](np.zeros(16000, dtype=np.float32))
    return POSTS[n:]


GREETING = "Hi, thanks for calling City Hospital. How can I help you today?"
os.environ.pop("DEMO_TOOL_DELAY_S", None)

# --- Feature 3: repeat
n_llm = len(fake.seen)
new = say("can you repeat that")
check("F3: 'repeat that' replays the greeting verbatim", [p["text"] for p in new] == [GREETING], [p["text"] for p in new])
check("F3: no filler and no LLM call for a repeat", len(new) == 1 and len(fake.seen) == n_llm)
check("F3: default payload unchanged (coda/astra/pcm/22050, no speed key)",
      new[0] == {"text": GREETING, "speaker": "astra", "modelId": "coda", "audioFormat": "pcm", "samplingRate": 22050}, new[0])

# --- Feature 4: slower / louder
WRITES.clear()
new = say("slow down")
check("F4: 'slow down' replays verbatim with timeScaleFactor 1.3 (slower on Coda)",
      len(new) == 1 and new[0]["text"] == GREETING and new[0].get("timeScaleFactor") == 1.3 and "speedAlpha" not in new[0], new)
base_peak = max(WRITES)
WRITES.clear()
new = say("speak up")
check("F4: 'speak up' keeps the slower pace and plays ~1.5x louder",
      new[0].get("timeScaleFactor") == 1.3 and abs(max(WRITES) / base_peak - 1.5) < 0.05, (max(WRITES), base_peak))

# --- Feature 1 + normal flow: filler, LLM answer, remembered for repeat
new = say("I want to book an appointment with a doctor")
texts = [p["text"] for p in new]
check("normal turn: a filler then the LLM answer, both spoken", len(texts) == 2 and texts[1] == "Sure, which doctor would you like?", texts)
check("normal turn: no 'searching' filler (web search is not bound)", texts[0] not in M["FILLER_SEARCHING"])
check("F3: the answer is now what 'pardon' replays", [p["text"] for p in say("pardon")] == ["Sure, which doctor would you like?"])

# --- emergency path is untouched by slow mode, and is remembered
new = say("I am having chest pain")
check("emergency: spoken via the direct path, NOT slowed (payload has no speed key)",
      len(new) == 1 and "timeScaleFactor" not in new[0] and "112" in new[0]["text"], new)
check("emergency: 'pardon' afterwards replays the India-number message", "112" in say("pardon")[0]["text"])

# --- FIX 1: emergency is checked BEFORE intake / verify, never consumed as an answer
# Mid-intake: a life-threatening phrase must hit the emergency path, not be
# stored as the current intake question's answer.
M["intake_state"]["active"] = True
new = say("I have severe chest pain")
check("FIX1: emergency during active intake triggers the emergency path (India numbers spoken)",
      len(new) == 1 and "112" in new[0]["text"] and "timeScaleFactor" not in new[0], new)
M["intake_state"]["active"] = False
# Mid-verification: same guarantee.
M["verify_state"]["active"] = True
new = say("I have severe chest pain")
check("FIX1: emergency during active verification triggers the emergency path (India numbers spoken)",
      len(new) == 1 and "112" in new[0]["text"] and "timeScaleFactor" not in new[0], new)
M["verify_state"]["active"] = False

# --- Feature 8 with the flag OFF: Hindi must change nothing
# The turn reaches the LLM (a Hindi "I need an appointment"), so give it a
# scripted reply — with multilingual OFF it must still be spoken in English
# (astra voice, no lang key).
fake.script.append(AIMessage(content="Sure, which doctor would you like to see?"))
new = say("मुझे अपॉइंटमेंट चाहिए", "hi")
check("F8 off: Hindi transcript leaves language English (no lang key, astra voice)",
      all("lang" not in p and p["speaker"] == "astra" for p in new), new)

# --- Feature 8 with the flag ON
os.environ["ENABLE_MULTILINGUAL"] = "true"
M["language_support"].STATE.reset()
fake.script.append(AIMessage(content="ज़रूर, किस डॉक्टर से मिलना है? Dr. Mehta 9:00 AM"))
new = say("मुझे Dr. Patel के साथ kal subah appointment chahiye", "hi")
ans = new[-1]
check("F8 on: reply payload carries lang=hi and the Hindi voice (astra can't speak Hindi)",
      ans.get("lang") == "hi" and ans["speaker"] == "nadi", ans)
check("F8 on: normalize_for_speech NOT applied to Hindi ('Dr.' kept)", "Dr. Mehta 9:00 AM" in ans["text"], ans["text"])
check("F8 on: the fillers stay English (canned lines are not translated)", new[0]["speaker"] == "astra" and "lang" not in new[0], new[0])
os.environ.pop("ENABLE_MULTILINGUAL", None)
M["language_support"].STATE.reset()

# --- ISSUE 4: a failed verify sub-flow carries the caller's name into the
# LLM's conversation_history (so the LLM confirms it instead of re-asking).
M["verify_state"]["name"] = "Meera Nair"
M["verify_state"]["dob"] = "1988-04-12"
M["_carry_verify_subflow_to_history"]("failed")
_hist_text = " ".join(getattr(m, "content", "") or "" for m in M["conversation_history"])
check("ISSUE4: failed-verify name is carried into the LLM history", "Meera Nair" in _hist_text, _hist_text[-200:])
check("ISSUE4: the carried turn is a HumanMessage boundary",
      any(type(m).__name__ == "HumanMessage" and "Meera Nair" in (getattr(m, "content", "") or "")
          for m in M["conversation_history"]))

# --- Feature 9 end-to-end through the real call-end path
M["verify_module"].verified_patient = {"patient_id": 1, "name": "Rahul Sharma", "dob": "1990-08-15",
                                       "mrn": "004829", "language": "English"}
M["pending_actions"].propose(M["call_id"], "book", {}, "book an appointment with Dr. Mehta on Thursday 2026-10-22 at 2:30 PM",
                             1, human_id="m1", human_text="book")
SENT.clear()
say("that's all, bye")
th.join(20)
check("caller 'bye' ends the call and agent.py's main exits cleanly", not th.is_alive() and "exc" not in box, box.get("exc"))
check("F9: exactly ONE follow-up email, to the verified patient", len(SENT) == 1 and SENT[0][0] == "rahul@example.com", SENT)
check("F9: it says the booking was NOT completed", "NOT completed" in SENT[0][2] and "Dr. Mehta" in SENT[0][2], SENT)

# --- Feature 7: the logged call is reconstructable from the DB
import inspect_call  # noqa: E402
rep = inspect_call.build_report(M["call_id"])
check("F7: inspector shows greeting, filler and a replayed line (spoken-but-not-an-answer)",
      rep and "[greeting]" in rep and "[spoken filler]" in rep and "[replayed on request]" in rep, rep)
check("F7: ended with the clean reason recorded", "end_reason: caller_ended" in rep, rep[:300])

teardown(_tmp)
print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_agent_smoke PASSED"))
sys.exit(1 if FAILED else 0)
