"""server.py — browser front-end for the Hospital Voice Agent.

Second front-end over the SAME pipeline as `python agent.py`. It does not
re-implement any turn routing: it only moves audio bytes in and out of
agent.py's pluggable seams.

  * mic in   : browser → binary Int16 PCM @16kHz → float32 → agent.feed_audio()
  * agent out: agent's output hook → float32 chunks → Int16 PCM @22050 → browser

Run:  uvicorn server:app --host 0.0.0.0 --port 8000   (then open http://localhost:8000)
See readme.md for the HTTPS / secure-context note for phones.
"""
import asyncio
import json
import threading
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import agent  # heavy import (loads Silero VAD + speaker model) — happens once at startup
import llm_providers
from web_audio import float32_to_pcm16, incoming_mic_frame

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
def index():
    return FileResponse("static/index.html")


@app.get("/manifest.json")
def manifest():
    return FileResponse("static/manifest.json")


@app.get("/api/llm-providers")
def llm_providers_list():
    """Provider metadata for the browser's "bring your own API key" dialog —
    labels, default model, where to get a key. No secrets in here."""
    return llm_providers.public_list()


# ── One call at a time ────────────────────
# The agent keeps a single set of module-level call state, so we serve exactly
# one live call. A second connection is politely turned away.
_call_lock = threading.Lock()
_in_call = False


@app.websocket("/ws/call")
async def ws_call(ws: WebSocket):
    """Drive one agent session over this socket. Protocol in readme.md."""
    global _in_call
    await ws.accept()

    with _call_lock:
        if _in_call:
            await ws.send_json({"type": "status", "state": "busy",
                                "message": "The line is busy. Please try again shortly."})
            await ws.close()
            return
        _in_call = True

    # ── Bring-your-own LLM key ────────────────────────────────────────────
    # This demo's STT/TTS/hosting costs are covered here, but the LLM calls
    # are not — those are the one cost that scales with strangers trying the
    # live demo. So the FIRST message on this socket must be the browser's
    # dialog config (see static/app.js), naming a provider + the visitor's
    # own key for it; everything else about the call is unaffected. No key
    # is ever written to disk or logged.
    llm_provider = None
    llm_api_key = None
    llm_model = None
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=10)
        first_text = first.get("text")
        cfg = json.loads(first_text) if first_text else {}
    except Exception:
        cfg = {}
    if isinstance(cfg, dict) and cfg.get("type") == "configure":
        llm_provider = (cfg.get("provider") or "").strip().lower()
        llm_api_key = (cfg.get("api_key") or "").strip()
        llm_model = (cfg.get("model") or "").strip() or None

    if not llm_api_key or llm_provider not in llm_providers.PROVIDERS:
        await ws.send_json({
            "type": "status", "state": "error",
            "message": ("Add your own API key (DeepSeek, OpenAI, Gemini, Grok, "
                        "or OpenRouter) before calling — tap the key icon."),
        })
        await ws.close()
        with _call_lock:
            _in_call = False
        return

    loop = asyncio.get_running_loop()
    conn = {"muted": False}          # per-connection mute flag (read by the mic loop)
    stop_status = threading.Event()  # stops the status poller when the call ends

    # ---- sync → async bridges (hook/poller run on agent threads) ----------
    def _send_json(obj):
        try:
            asyncio.run_coroutine_threadsafe(ws.send_json(obj), loop)
        except Exception:
            pass

    def _send_bytes(data):
        try:
            fut = asyncio.run_coroutine_threadsafe(ws.send_bytes(data), loop)
            fut.result(timeout=5)     # backpressure: don't outrun the socket
            return True
        except Exception:
            return False

    # ---- OUTPUT hook: agent audio chunk → browser --------------------------
    # Called on the agent's playback thread, once per PLAYBACK_BLOCK, with the
    # generation-token fence already applied upstream. block=None is the flush
    # signal play_interruptible sends when the token went stale (barge-in):
    # mirror local playback stopping by telling the browser to drop its queue.
    def on_agent_audio(block, samplerate, my_token):
        if block is None:
            _send_json({"type": "stop_audio"})
            return True
        return _send_bytes(float32_to_pcm16(block))

    # ---- status poller: derive listening/thinking/speaking from the agent --
    def status_loop():
        last = None
        while not stop_status.is_set():
            s = agent.current_status()
            if s != last:
                last = s
                _send_json({"type": "status", "state": s})
            time.sleep(0.1)

    # ---- run the real agent session (blocking) in its own thread -----------
    def run():
        agent.run_session(use_local_audio=False, on_agent_audio=on_agent_audio,
                           llm_provider=llm_provider, llm_api_key=llm_api_key,
                           llm_model=llm_model)

    session_thread = threading.Thread(target=run, daemon=True, name="agent-session")
    status_thread = threading.Thread(target=status_loop, daemon=True, name="status-poll")

    try:
        _send_json({"type": "status", "state": "listening"})
        session_thread.start()
        status_thread.start()

        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            data_bytes = msg.get("bytes")
            data_text = msg.get("text")
            if data_bytes is not None:
                # Int16 PCM @16kHz mono mic frame → ring (unless muted).
                frame = incoming_mic_frame(data_bytes, conn["muted"])
                if frame is not None:
                    agent.feed_audio(frame)
            elif data_text is not None:
                try:
                    cmd = json.loads(data_text)
                except (ValueError, TypeError):
                    continue
                kind = cmd.get("type")
                if kind == "mute_mic":
                    conn["muted"] = bool(cmd.get("value"))
                elif kind == "end":
                    break
    except WebSocketDisconnect:
        pass
    finally:
        # Tell run_session's watchdog to exit; its finally does call cleanup
        # (end_call / follow-up / db flush), identical to the terminal path.
        stop_status.set()
        agent.shutdown_event.set()
        session_thread.join(timeout=12)
        with _call_lock:
            _in_call = False
        try:
            await ws.close()
        except Exception:
            pass
