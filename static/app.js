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
  const callHint = document.getElementById("callHint");
  const muteBtn = document.getElementById("muteBtn");
  const speakerBtn = document.getElementById("speakerBtn");
  const statusText = document.getElementById("statusText");
  const statusDot = document.getElementById("statusDot");

  let ws = null;
  let wsConfigured = false; // true only once the configure message has been sent
  let inCall = false;
  let muted = false;
  let speakerOn = true;

  // ---- "bring your own API key" ------------------------------------------
  // Kept in sessionStorage only: gone when the tab closes, never sent
  // anywhere but straight into this one call's websocket handshake.
  const KEY_STORAGE = "cityhospital_llm_key";
  let providerCatalog = {}; // from /api/llm-providers: { provider: {label, default_model, key_help_url, needs_model_field} }

  const openKeyModalBtn = document.getElementById("openKeyModalBtn");
  const closeKeyModalBtn = document.getElementById("closeKeyModalBtn");
  const saveKeyBtn = document.getElementById("saveKeyBtn");
  const keyModalOverlay = document.getElementById("keyModalOverlay");
  const keyModalError = document.getElementById("keyModalError");
  const providerSelect = document.getElementById("providerSelect");
  const apiKeyInput = document.getElementById("apiKeyInput");
  const toggleKeyVisibility = document.getElementById("toggleKeyVisibility");
  const modelField = document.getElementById("modelField");
  const modelInput = document.getElementById("modelInput");
  const keyHelpLink = document.getElementById("keyHelpLink");
  const keyLinkText = document.getElementById("keyLinkText");

  function getStoredKeyConfig() {
    try {
      const raw = sessionStorage.getItem(KEY_STORAGE);
      return raw ? JSON.parse(raw) : null;
    } catch (e) { return null; }
  }

  function setStoredKeyConfig(cfg) {
    try { sessionStorage.setItem(KEY_STORAGE, JSON.stringify(cfg)); } catch (e) {}
  }

  function refreshCallAvailability() {
    const cfg = getStoredKeyConfig();
    const ready = !!(cfg && cfg.provider && cfg.api_key);
    callBtn.disabled = !ready || inCall;
    if (ready) {
      const label = (providerCatalog[cfg.provider] || {}).label || cfg.provider;
      keyLinkText.textContent = label + " key set";
      callHint.textContent = "";
    } else {
      keyLinkText.textContent = "Add your API key";
      callHint.textContent = inCall ? "" : "Add your API key above to start a call.";
    }
    return ready;
  }

  function onProviderChange() {
    const p = providerSelect.value;
    const meta = providerCatalog[p];
    if (!meta) return;
    modelField.hidden = !meta.needs_model_field;
    modelInput.placeholder = meta.default_model || "";
    keyHelpLink.href = meta.key_help_url || "#";
    keyHelpLink.textContent = "Get a key from " + meta.label + " ↗";
  }

  function populateProviderSelect(cfg) {
    providerSelect.innerHTML = "";
    Object.keys(providerCatalog).forEach((key) => {
      const opt = document.createElement("option");
      opt.value = key;
      opt.textContent = providerCatalog[key].label;
      providerSelect.appendChild(opt);
    });
    if (cfg && cfg.provider && providerCatalog[cfg.provider]) providerSelect.value = cfg.provider;
    onProviderChange();
  }

  async function loadProviderCatalog() {
    try {
      const resp = await fetch("/api/llm-providers");
      providerCatalog = await resp.json();
    } catch (e) {
      // Falls back to whatever's already in the <select> (none, if the
      // fetch failed) — the Save button still validates before storing.
      providerCatalog = {};
    }
    const cfg = getStoredKeyConfig();
    populateProviderSelect(cfg);
    if (cfg) {
      apiKeyInput.value = cfg.api_key || "";
      modelInput.value = cfg.model || "";
    }
    refreshCallAvailability();
  }

  function openKeyModal() {
    const cfg = getStoredKeyConfig();
    populateProviderSelect(cfg);
    apiKeyInput.value = (cfg && cfg.api_key) || "";
    modelInput.value = (cfg && cfg.model) || "";
    keyModalError.textContent = "";
    keyModalOverlay.hidden = false;
  }

  function closeKeyModal() {
    keyModalOverlay.hidden = true;
  }

  function saveKey() {
    const provider = providerSelect.value;
    const api_key = apiKeyInput.value.trim();
    const model = modelInput.value.trim();
    if (!provider || !providerCatalog[provider]) {
      keyModalError.textContent = "Choose a provider.";
      return;
    }
    if (!api_key) {
      keyModalError.textContent = "Enter an API key.";
      return;
    }
    setStoredKeyConfig({ provider, api_key, model });
    keyModalError.textContent = "";
    closeKeyModal();
    refreshCallAvailability();
  }

  openKeyModalBtn.addEventListener("click", openKeyModal);
  closeKeyModalBtn.addEventListener("click", closeKeyModal);
  saveKeyBtn.addEventListener("click", saveKey);
  providerSelect.addEventListener("change", onProviderChange);
  toggleKeyVisibility.addEventListener("click", () => {
    const show = apiKeyInput.type === "password";
    apiKeyInput.type = show ? "text" : "password";
    toggleKeyVisibility.textContent = show ? "Hide" : "Show";
  });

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
    refreshCallAvailability(); // re-enables the Call button once inCall clears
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
    // wsConfigured gates this on top of the OPEN check so the first bytes on
    // the socket are always the configure message, never a stray mic frame.
    if (!inCall || muted || !ws || ws.readyState !== WebSocket.OPEN || !wsConfigured) return;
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
    wsConfigured = false;
    ws = new WebSocket(`${proto}://${location.host}/ws/call`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      // Always the first message on the socket — server.py refuses to start
      // the call without it. Comes straight from the key the person typed
      // into the dialog; never persisted server-side.
      const cfg = getStoredKeyConfig() || {};
      ws.send(JSON.stringify({
        type: "configure",
        provider: cfg.provider || "",
        api_key: cfg.api_key || "",
        model: cfg.model || "",
      }));
      wsConfigured = true;
    };
    ws.onmessage = (ev) => {
      if (ev.data instanceof ArrayBuffer) { enqueueAgentAudio(ev.data); return; }
      let msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (msg.type === "status") {
        if (msg.state === "busy") { setStatus("", msg.message || "Line busy — try again shortly."); endCall(true); }
        else if (msg.state === "error") { setStatus("", msg.message || "Couldn't start the call."); endCall(true); openKeyModal(); }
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
    if (!refreshCallAvailability()) { openKeyModal(); return; }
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

  // ---- init ---------------------------------------------------------------
  // Every fresh visit (sessionStorage is empty) opens the key dialog
  // automatically; closing the tab clears the stored key.
  loadProviderCatalog().then(() => {
    if (!getStoredKeyConfig()) openKeyModal();
  });
})();
