/* Hospital Voice Agent — browser front-end.
 *
 * Full-duplex: the mic stays open while the agent talks so barge-in works.
 * Mic  -> downsample to 16kHz mono Int16 PCM -> WS binary frames.
 * Agent -> WS binary Int16 PCM @22050 -> Web Audio playback queue.
 * No captions / no transcript anywhere, by design.
 */
(() => {
  "use strict";

  const AGENT_RATE = 22050;   // Rime output rate (server sends this)
  const TARGET_RATE = 16000;  // what the agent's VAD/STT expects

  const callBtn = document.getElementById("callBtn");
  const muteBtn = document.getElementById("muteBtn");
  const speakerBtn = document.getElementById("speakerBtn");
  const statusText = document.getElementById("statusText");
  const statusDot = document.getElementById("statusDot");

  let ws = null;
  let inCall = false;
  let muted = false;
  let speakerOn = true;

  let micStream = null;
  let micCtx = null;      // capture AudioContext (hardware rate)
  let micNode = null;     // AudioWorkletNode or ScriptProcessorNode
  let micSilent = null;   // zero-gain sink so the worklet is pulled without echo
  let playCtx = null;     // playback AudioContext @ AGENT_RATE
  let nextStartTime = 0;  // scheduling cursor for ordered playback
  let liveSources = [];   // currently scheduled AudioBufferSourceNodes

  let resampleCarry = 0;  // fractional read index carried across mic callbacks
  let resampleTail = null; // last sample of the previous block (for interpolation)

  // ---- UI ----------------------------------------------------------------
  function setStatus(state, text) {
    statusDot.className = "dot" + (state ? " " + state : "");
    if (text !== undefined) statusText.textContent = text;
    else if (state) statusText.textContent = state.charAt(0).toUpperCase() + state.slice(1) + "…";
  }
  function setCallUI(on) {
    inCall = on;
    callBtn.textContent = on ? "End" : "Call";
    callBtn.classList.toggle("in-call", on);
    muteBtn.disabled = !on;
    speakerBtn.disabled = !on;
    if (!on) {
      muted = false; speakerOn = true;
      muteBtn.setAttribute("aria-pressed", "false"); muteBtn.textContent = "🎙️ Mic on";
      speakerBtn.setAttribute("aria-pressed", "true"); speakerBtn.textContent = "🔊 Speaker on";
    }
  }

  // ---- mic downsampling (linear) -----------------------------------------
  function resampleTo16k(input, srcRate) {
    const ratio = srcRate / TARGET_RATE;
    if (ratio <= 1.0) { // already <= 16k: pass through as-is
      return input;
    }
    const out = [];
    let idx = resampleCarry;
    const prevTail = resampleTail;
    const sampleAt = (i) => {
      if (i < 0) return prevTail == null ? input[0] : prevTail;
      const lo = Math.floor(i), hi = lo + 1, frac = i - lo;
      const a = input[lo], b = hi < input.length ? input[hi] : input[input.length - 1];
      return a + (b - a) * frac;
    };
    while (idx < input.length) {
      out.push(sampleAt(idx));
      idx += ratio;
    }
    resampleCarry = idx - input.length; // fractional leftover for next block
    resampleTail = input[input.length - 1];
    return Float32Array.from(out);
  }

  function floatToPcm16(float32) {
    const buf = new ArrayBuffer(float32.length * 2);
    const view = new DataView(buf);
    for (let i = 0; i < float32.length; i++) {
      let s = Math.max(-1, Math.min(1, float32[i]));
      view.setInt16(i * 2, Math.round(s * 32767), true); // little-endian
    }
    return buf;
  }

  function handleMicFrame(float32) {
    if (!inCall || muted || !ws || ws.readyState !== WebSocket.OPEN) return;
    const ds = resampleTo16k(float32, micCtx.sampleRate);
    if (ds.length) ws.send(floatToPcm16(ds));
  }

  // ---- playback ----------------------------------------------------------
  function pcm16ToFloat(arrayBuffer) {
    const view = new DataView(arrayBuffer);
    const n = Math.floor(arrayBuffer.byteLength / 2);
    const out = new Float32Array(n);
    for (let i = 0; i < n; i++) out[i] = view.getInt16(i * 2, true) / 32768;
    return out;
  }

  function enqueueAgentAudio(arrayBuffer) {
    if (!speakerOn || !playCtx) return;
    const float32 = pcm16ToFloat(arrayBuffer);
    if (!float32.length) return;
    const buffer = playCtx.createBuffer(1, float32.length, AGENT_RATE);
    buffer.copyToChannel(float32, 0);
    const src = playCtx.createBufferSource();
    src.buffer = buffer;
    src.connect(playCtx.destination);
    const now = playCtx.currentTime;
    const startAt = Math.max(now, nextStartTime);
    src.start(startAt);
    nextStartTime = startAt + buffer.duration;
    liveSources.push(src);
    src.onended = () => { liveSources = liveSources.filter((s) => s !== src); };
  }

  function flushPlayback() { // on barge-in / speaker off
    liveSources.forEach((s) => { try { s.stop(); } catch (e) {} });
    liveSources = [];
    nextStartTime = playCtx ? playCtx.currentTime : 0;
  }

  // ---- websocket ---------------------------------------------------------
  function openSocket() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/call`);
    ws.binaryType = "arraybuffer";
    ws.onmessage = (ev) => {
      if (ev.data instanceof ArrayBuffer) { enqueueAgentAudio(ev.data); return; }
      let msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (msg.type === "status") {
        if (msg.state === "busy") { setStatus("", msg.message || "Line busy — try again shortly."); endCall(true); }
        else setStatus(msg.state);
      } else if (msg.type === "stop_audio") {
        flushPlayback();
      }
    };
    ws.onclose = () => { if (inCall) endCall(true); };
    ws.onerror = () => { setStatus("", "Connection error."); };
  }

  // ---- mic capture graph -------------------------------------------------
  const WORKLET_SRC = `
    class CaptureProcessor extends AudioWorkletProcessor {
      process(inputs) {
        const ch = inputs[0] && inputs[0][0];
        if (ch && ch.length) this.port.postMessage(ch.slice(0));
        return true;
      }
    }
    registerProcessor('capture', CaptureProcessor);`;

  async function startMicGraph() {
    micCtx = new (window.AudioContext || window.webkitAudioContext)();
    const source = micCtx.createMediaStreamSource(micStream);
    micSilent = micCtx.createGain();
    micSilent.gain.value = 0; // pull the node without routing mic to the speaker
    micSilent.connect(micCtx.destination);
    try {
      const blobUrl = URL.createObjectURL(new Blob([WORKLET_SRC], { type: "application/javascript" }));
      await micCtx.audioWorklet.addModule(blobUrl);
      URL.revokeObjectURL(blobUrl);
      micNode = new AudioWorkletNode(micCtx, "capture");
      micNode.port.onmessage = (e) => handleMicFrame(e.data);
      source.connect(micNode);
      micNode.connect(micSilent);
    } catch (err) {
      // ScriptProcessor fallback (older browsers / no AudioWorklet)
      micNode = micCtx.createScriptProcessor(4096, 1, 1);
      micNode.onaudioprocess = (e) => handleMicFrame(new Float32Array(e.inputBuffer.getChannelData(0)));
      source.connect(micNode);
      micNode.connect(micSilent);
    }
  }

  // ---- call lifecycle ----------------------------------------------------
  async function startCall() {
    try {
      // Unlock/resume audio INSIDE the user gesture (mobile autoplay policy).
      playCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: AGENT_RATE });
      await playCtx.resume();
      nextStartTime = playCtx.currentTime;

      micStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        video: false,
      });
      resampleCarry = 0; resampleTail = null;
      await startMicGraph();
      openSocket();
      setCallUI(true);
      setStatus("listening", "Connecting…");
    } catch (err) {
      setStatus("", "Mic/permission error: " + (err && err.message ? err.message : err));
      teardownAudio();
    }
  }

  function teardownAudio() {
    if (micNode) { try { micNode.disconnect(); } catch (e) {} micNode = null; }
    if (micSilent) { try { micSilent.disconnect(); } catch (e) {} micSilent = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    if (micCtx) { try { micCtx.close(); } catch (e) {} micCtx = null; }
    flushPlayback();
    if (playCtx) { try { playCtx.close(); } catch (e) {} playCtx = null; }
  }

  function endCall(remote) {
    if (ws && ws.readyState === WebSocket.OPEN && !remote) {
      try { ws.send(JSON.stringify({ type: "end" })); } catch (e) {}
    }
    if (ws) { try { ws.close(); } catch (e) {} ws = null; }
    teardownAudio();
    setCallUI(false);
    if (!remote) setStatus("", "Call ended");
  }

  // ---- buttons -----------------------------------------------------------
  callBtn.addEventListener("click", () => { inCall ? endCall(false) : startCall(); });

  muteBtn.addEventListener("click", () => {
    if (!inCall) return;
    muted = !muted;
    muteBtn.setAttribute("aria-pressed", muted ? "true" : "false");
    muteBtn.textContent = muted ? "🚫 Mic muted" : "🎙️ Mic on";
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "mute_mic", value: muted }));
  });

  speakerBtn.addEventListener("click", () => {
    if (!inCall) return;
    speakerOn = !speakerOn;
    speakerBtn.setAttribute("aria-pressed", speakerOn ? "true" : "false");
    speakerBtn.textContent = speakerOn ? "🔊 Speaker on" : "🔇 Speaker off";
    if (!speakerOn) flushPlayback(); // drop any buffered agent audio immediately
  });

  window.addEventListener("pagehide", () => { if (inCall) endCall(false); });
})();
