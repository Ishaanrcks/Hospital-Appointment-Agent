# Hospital Voice Agent

Voice-native inbound phone agent for "City Hospital" (Deepgram STT -> DeepSeek/LangGraph -> Rime TTS).

- Test everything (no mic / keys / network): `python run_tests.py`
- What changed and why: `CHANGES_FEATURES.md`   - Evidence for the Rime PS: `RIME_EVIDENCE.md`
- Inspect a call from the DB: `python inspect_call.py <call_id>` (or `--latest`)

Both front-ends below share ONE pipeline (`agent.run_session(...)`) — the turn
routing (emergency / scope / verify / intake / repeat / delivery / graph) is
identical; only where audio enters/leaves differs. Needs `.env` values — see
`.env.example`; never commit real keys.

## Run — terminal (local mic + speaker, unchanged)

```
python agent.py
```

## Run — web (browser mic + speaker)

Install the extra web deps on top of the core ones, then start the server:

```
pip install -r requirements.txt -r requirements-web.txt
uvicorn server:app --host 0.0.0.0 --port 8000
```

Then open <http://localhost:8000>. One call at a time (a second visitor sees a
"line busy" message). Press **Call** to connect, **Mic** to mute/unmute,
**Speaker** to silence the agent's audio locally, **End** to hang up. The mic
stays open while the agent talks, so you can interrupt (barge-in).

### Microphone needs a secure context

Browsers only grant `getUserMedia` on a secure origin.

- **Same machine:** `http://localhost:8000` counts as secure — nothing extra.
- **Another device (e.g. a phone):** `http://<LAN-ip>:8000` is **not** secure,
  so the mic is blocked. Use HTTPS. Easiest options:
  - **Self-signed cert** (documented, not implemented here):
    ```
    # one-off cert for local testing
    openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj "/CN=localhost"
    uvicorn server:app --host 0.0.0.0 --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem
    ```
    Then open `https://<LAN-ip>:8000` and accept the browser warning.
  - **A tunnel** (e.g. an HTTPS dev tunnel/ngrok) that terminates TLS for you —
    just point it at port 8000. (Not implemented here; documented only.)
