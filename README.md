# City Hospital Voice Agent

A voice-native phone/web agent that books, reschedules, and cancels hospital
appointments end to end over a real-time spoken conversation — no screen, no
forms, no hold music.

**Live demo:** https://dataforge-desk.duckdns.org/

![City Hospital voice assistant web UI](docs/screenshot.png)

Built for the **DataForge × Rime Hackathon Challenge**: build a voice-native
product where removing speech would make it materially worse, and prove it
handles one hard voice-engineering problem under realistic conditions. This
project targets **healthcare appointment scheduling by phone/voice** and proves
two hard problems at once (see [`RIME_EVIDENCE.md`](RIME_EVIDENCE.md)):
**conversation continuity during tool work** (the agent keeps listening, lets
the caller interrupt and change their request mid-lookup, and never speaks a
stale result) and **pronunciation and controlled delivery** (medical record
numbers, drug names, dosages, and times are rewritten so Rime says them
correctly instead of spelling them out digit-by-digit or mangling them).

## Why voice, and why this is hard

A hospital appointment desk is a phone-first problem: patients calling to book,
reschedule, or ask "what did you just say my MRN was?" are not going to open an
app. A chatbot with a "play" button bolted on would not capture this — the
interaction has to tolerate a caller talking over the agent, changing their
mind mid-sentence, or mishearing a number, because that's what a real phone
call is. Removing speech here doesn't just make the product worse, it makes it
a different, far less useful product (a web form).

Two voice failure modes matter most for a clinical phone line:
- **If the agent can't handle interruption,** a caller who says "actually,
  make it 3:30 instead" while the agent is mid-sentence either gets ignored or,
  worse, has their *original* request silently booked anyway.
- **If the agent can't pronounce clinical data correctly,** a caller hears
  "M-R-N-zero-zero-four-eight-two-nine" slurred as one word, or a drug name
  butchered, and has no way to know the booking/record it just confirmed is
  actually correct.

## What the agent does

- Books, reschedules, and cancels appointments against a real SQLite schema
  (doctors, schedules, patients, insurance, bills, prescriptions, emergency
  cases) via a LangGraph tool-calling agent, not scripted menus.
- Verifies caller identity before touching any patient record.
- Detects medical emergencies in the transcript and escalates instead of
  continuing the booking flow.
- Runs a short pre-visit intake (symptoms, pain level, allergies) when needed.
- Confirms irreversible actions (book/cancel) with an explicit propose → confirm
  step, so "yes" always closes a loop the caller can see.
- Lets the caller say "repeat that" or ask the agent to slow down / speak
  louder, mid-call.
- Optionally routes Hindi/Hinglish callers to a Hindi voice (flag-gated, off by
  default).
- Emails a follow-up if the call drops or ends abnormally.
- Reconstructs exactly what a caller heard, from the database alone, for any
  past call (`python inspect_call.py <call_id>`).

## Rime integration

| | |
|---|---|
| **Model** | `coda` |
| **Speaker / voice** | `astra` (English), `nadi` (Hindi, flag-gated) |
| **Language** | `en` by default; `hi` when `ENABLE_MULTILINGUAL=true` and the transcript is detected as Hindi/Hinglish |
| **Endpoint** | `https://users.rime.ai/v1/rime-tts` |
| **Audio format / transport** | `pcm`, 22050 Hz, streamed over HTTPS (`Accept: audio/pcm`) and played back incrementally so speech starts before the full response is rendered |

Rime provides 100% of the spoken output in both front ends (terminal mic/speaker
and browser). The active provider is never silently swapped — if `RIME_API_KEY`
is unset, TTS calls fail loudly rather than falling back to another engine.

Every line sent to Rime passes through `normalize.py` first (`MRN 004829` →
"M R N zero zero four, eight two nine"; `25mg` → "25 milligrams"; `03/03` →
"March 3rd") so clinical data is spoken the way a person would say it, not
read character-by-character. See [`RIME_EVIDENCE.md`](RIME_EVIDENCE.md) for
real before/after output and the full-duplex interrupt test with measured
timings.

## Architecture

```
caller (phone mic/speaker, or browser mic/speaker)
        │
        ▼
 agent.py (terminal)  or  server.py + static/ (browser, WebSocket)
        │  Deepgram STT → transcript
        ▼
 graph.py  — LangGraph agent (DeepSeek, tool-calling)
        │  routes through: emergency check → scope guard → verify → intake
        │  → booking/cancel/reschedule tools → confirm gate
        ▼
 db.py / _db.py  — SQLite (WAL), schema in data/schema.sql
        │
        ▼
 voice_controls.py → Rime TTS (coda/astra, pcm 22050Hz) → playback
```

Both front ends share one pipeline (`agent.run_session(...)`); only where audio
enters/leaves differs (`sounddevice` mic/speaker vs. a browser WebSocket via
`web_audio.py`). One call at a time — a second visitor sees "line busy".

Supporting modules: `emergency.py` (keyword-based triage), `verify.py`
(identity check), `intake.py` (pre-visit questions), `pending_actions.py`
(propose/confirm state with a TTL), `subflow_context.py` (carries context
across verify/intake sub-flows), `audio_gate.py` (echo/barge-in thresholds for
open-speaker setups), `language_support.py` (Hindi routing),
`call_followup.py` + `mailer.py` (dropped-call email), `hospital_config.py`
(hours, single source of truth for what's bookable).

## Third-party services

| Service | Role | Required |
|---|---|---|
| [Rime](https://rime.ai) | Text-to-speech (primary spoken output) | Yes |
| [Deepgram](https://deepgram.com) | Speech-to-text | Yes |
| [DeepSeek](https://deepseek.com) (OpenAI-compatible API) | Reasoning / tool-calling LLM — terminal mode / local dev only | Yes, for `python agent.py` |
| [SerpAPI](https://serpapi.com) | Optional open-web search tool | No (off by default) |
| SMTP (e.g. Gmail) | Dropped-call follow-up email | No (`MAIL_ENABLED=false` by default) |

### Bring your own LLM key (live web demo)

STT, TTS and hosting for the [live demo](https://dataforge-desk.duckdns.org/)
are covered by the project; the LLM call is the one cost that scales with how
many strangers try it, so the web front end (`static/`) asks each visitor for
their own key instead of spending the host's `DEEPSEEK_API_KEY`:

- On first load, a dialog asks for a provider — **DeepSeek, OpenAI, Gemini
  (Google AI Studio), Grok (xAI), or OpenRouter** — and an API key for it.
- The key is kept in that browser tab's `sessionStorage` only (gone when the
  tab closes), sent once over the call's websocket, and used for that call's
  LLM responses alone. It is never written to disk or logged, and it has no
  effect on Deepgram/Rime, which stay on the host's own keys.
- `python agent.py` (terminal mode) is unaffected — with no key supplied it
  keeps using `DEEPSEEK_API_KEY` from `.env`, exactly as before this existed.
- Implementation: `llm_providers.py` (the provider registry), `server.py`
  (`/api/llm-providers` + the websocket's required first "configure" message),
  `agent.py`/`graph.py` (`configure_llm()`/`clear_llm()`, called once per call
  from `run_session()`), and the dialog in `static/index.html`/`static/app.js`.

## Setup

```bash
git clone <this-repo>
cd Hospital-Appointment-Agent
cp .env.example .env            # fill in RIME_API_KEY, DEEPGRAM_API_KEY, DEEPSEEK_API_KEY
pip install -r requirements.txt

python init_db.py                                   # create the (empty) schema
python load_seed_file.py data/seed_schedules.sql     # doctor availability (after you have doctors)
python load_seed_file.py data/synthetic_hospital_demo_migrated.sql  # optional demo dataset
```

**Terminal mode** (local mic + speaker):
```bash
python agent.py
```

**Web mode** (browser mic + speaker):
```bash
pip install -r requirements.txt -r requirements-web.txt
uvicorn server:app --host 0.0.0.0 --port 8000
```
Open <http://localhost:8000>. A second visitor while a call is active sees a
"line busy" message instead of joining. Microphone access needs a secure
context — `localhost` is exempt; a LAN IP needs HTTPS or a tunnel (see inline
comments in `server.py`/`static/index.html` for the self-signed-cert option).

**Run the tests** (no mic, no API keys, no network — everything hardware/vendor
is stubbed or faked):
```bash
python run_tests.py
```

**Inspect a real call from the database:**
```bash
python inspect_call.py <call_id>    # or --latest
```

## Deployment

The live demo runs on a single AWS EC2 instance:

```
Browser/phone (PWA: static/) ── HTTPS/WSS :443 ──▶ Caddy (reverse proxy, auto Let's Encrypt TLS)
                                                        │
                                                        ▼
                                          Uvicorn/FastAPI 127.0.0.1:8000 (server.py)
                                                        │
                                                        ▼
                                    agent.py pipeline (Silero VAD, Resemblyzer,
                                      Deepgram STT, LangGraph+DeepSeek, Rime TTS)
                                                        │
                                                        ▼
                                              SQLite (hospital.db, WAL)
```

- **Instance size matters:** loading PyTorch + Silero VAD + Resemblyzer at
  startup needs at least a 2 GiB-RAM instance (e.g. `t3.small`); a 1 GiB
  `t3.micro` OOM-kills during that import.
- **Caddy** fronts the app for automatic HTTPS (required — browsers only grant
  microphone access on a secure origin) and reverse-proxies to Uvicorn on
  localhost.
- **Process management** is a `systemd` unit (`Restart=always`) running
  `uvicorn server:app --env-file .env --host 127.0.0.1 --port 8000`, so the
  service survives reboots and crashes.
- **Secrets and the database are never in git:** `.env` and `hospital.db` are
  copied to the server out of band (`scp`), not generated there — `init_db.py`
  is for first-time/local setup, not for re-running over a live production
  database.

## Known limitations

- Hindi mode (`ENABLE_MULTILINGUAL=true`) does not normalize numbers/dates, and
  Roman-script Hinglish detection is a keyword heuristic, not a language model.
- `normalize.py`'s MRN rewrite only fires when digits directly follow "MRN"
  ("MRN 007731", not "MRN is 004829") — see `RIME_EVIDENCE.md` for the exact
  before/after cases this does and doesn't catch.
- Terminal mode's echo/barge-in gating (`audio_gate.py`) is tuned for an
  open-speaker setup and self-calibrates per room/mic; it is not a replacement
  for a headset in a noisy environment.
- Only one call is served at a time, by design (module-level call state) —
  concurrent calls are explicitly out of scope, not an oversight.
- Covert/adversarial inputs aside, the web-search tool is off by default
  precisely because an always-on open-web tool is its own scope risk for a
  clinical phone line.

## Failure behavior

- Missing `RIME_API_KEY` / `DEEPGRAM_API_KEY` / `DEEPSEEK_API_KEY`: the
  relevant call fails loudly (no silent fallback to a different provider).
- Web demo, no LLM key supplied (or an invalid provider): the websocket
  refuses to start the call and the dialog reopens, rather than silently
  spending the host's own key.
- Emergency keywords in the transcript short-circuit the booking flow entirely
  and route to the escalation message, regardless of what else is in progress.
- A dropped or abnormally ended call triggers a best-effort follow-up email
  (if `MAIL_ENABLED=true`) summarizing what was/wasn't confirmed; nothing is
  silently booked on disconnect.
- Database writes for book/cancel are gated behind an explicit confirm step,
  so a dropped connection mid-conversation cannot leave a half-applied,
  unconfirmed change.

## Project layout

```
agent.py, server.py          entry points (terminal / web)
graph.py                     LangGraph agent + tools
db.py, _db.py, mock_db.py    SQLite access + fakes for tests
intake.py, verify.py, emergency.py, pending_actions.py, subflow_context.py
voice_controls.py, normalize.py, language_support.py, audio_gate.py, web_audio.py
mailer.py, call_followup.py  dropped-call email
hospital_config.py           hours / "what's bookable" single source of truth
llm_providers.py              bring-your-own LLM key provider registry (web demo)
static/                      browser front end
data/                        schema.sql + seed data
tests/                       python run_tests.py runs all of these
evidence/, RIME_EVIDENCE.md  the hard-voice-problem claims + repeatable proof
init_db.py, load_seed_file.py, inspect_call.py, check_audio_devices.py   CLI tools
```
