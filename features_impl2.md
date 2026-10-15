# DATAFORGE: Clinical Multi-Agent Architecture & WebRTC Voice System Specification

This specification outlines the architectural upgrade of the DATAFORGE healthcare assistant from a local, single-agent appointment script into an enterprise-grade, distributed Multi-Agent System (MAS). It details the user experience, file-level modifications across the DATAFORGE repository, the real-time WebRTC audio pipeline, and zero-cost cloud deployment.

---

## 1. Multi-Agent Architecture Overview

The upgraded system migrates `agent.py` and `graph.py` from a linear appointment router into a hierarchical multi-agent state machine.

```text
                                  [ Incoming Audio Stream ]
                                             │
                                             ▼
                                  [ WebRTC Gateway / VAD ]
                                             │
                                             ▼
                              ┌─────────────────────────────┐
                              │  Supervisor / Router Agent  │
                              └──────────────┬──────────────┘
                                             │
         ┌───────────────────┬───────────────┴───────────────┬───────────────────┐
         ▼                   ▼                               ▼                   ▼
┌─────────────────┐ ┌─────────────────┐             ┌─────────────────┐ ┌─────────────────┐
│ Patient Triage  │ │ Doctor Copilot  │             │ Records & Lab   │ │ Operations &    │
│  & Intake Agent │ │      Agent      │             │ Retrieval Agent │ │ Queue Agent     │
└────────┬────────┘ └────────┬────────┘             └────────┬────────┘ └────────┬────────┘
         │                   │                               │                   │
         └───────────────────┴───────────────┬───────────────┴───────────────────┘
                                             │
                                             ▼
                              ┌─────────────────────────────┐
                              │ Shared State & Tools Engine │
                              │ (hospital.db, mailer, SMS)  │
                              └─────────────────────────────┘
```

### Core System Roles

* **Supervisor Router:** Inspects authenticated caller profile (Patient vs. Doctor vs. Diagnostic Lab) and conversation intent, delegating control to the respective domain graph.
* **Patient Triage & Intake Agent:** Handles structured intake, Red-Flag symptom screening via `emergency.py`, and appointment scheduling.
* **Doctor Copilot Agent:** Handles physician schedule lookups, emergency leave cascading, and voice-dictated consultation summaries.
* **Records & Lab Retrieval Agent:** Manages authenticated, zero-hallucination prescription readouts and lab report lookups.
* **Operations & Queue Agent:** Computes dynamic OPD token delays, cashless insurance eligibility, and surgical pre-procedure verification.

---

## 2. Feature Specifications & File Changes

### Feature 1: Doctor-Facing Copilot & OPD Cascade Management
* **UX Problem & Impact:** When a physician is delayed in surgery or takes emergency leave, receptionists manually call dozens of patients. Patients wait hours in crowded waiting rooms without updates.
* **Experience Example:**
  * **Doctor:** *"I'm stuck in an emergency laparoscopy. Delay my morning OPD by 45 minutes, and cancel my slots after 4 PM—I need emergency leave for personal reasons."*
  * **Copilot:** *"Understood. 14 patients in your morning OPD queue have been notified of the 45-minute delay via SMS. For your 4 PM–6 PM slots, 6 consultations are affected. 4 have been offered slots with Dr. Ananya (same department), and 2 have been sent rescheduling links via email."*
* **Required Code Modifications:**
  * `hospital_config.py`: Add doctor authentication tokens and department cross-coverage rules.
  * `graph.py`: Define `doctor_copilot_subgraph` with nodes: `adjust_queue_delay`, `apply_physician_leave`, `cascade_reschedule`.
  * `db.py`: Implement `update_doctor_availability()` and `reschedule_affected_appointments()` wrapped in an ACID SQLite transaction to prevent race conditions.
  * `mailer.py`: Add templated outbound notifications: `send_opd_delay_notice()` and `send_cancellation_options()`.

---

### Feature 2: Post-Consultation Triage & Intern-First Escalation
* **UX Problem & Impact:** Patients calling with side effects or post-op pain either get dismissed by general receptionists or unnecessarily interrupt senior surgeons mid-procedure.
* **Experience Example:**
  * **Patient:** *"I had my appendix removed 3 days ago by Dr. Rao. The incision is warm, red, and I've developed a fever."*
  * **Agent:** *"I understand your concern. To ensure you receive the right care immediately: Are you experiencing any chest pain, severe vomiting, or fainting?"*
  * **Patient:** *"No, just the fever and the red incision."*
  * **Agent:** *"Thank you for confirming. I am logging an urgent post-operative review and connecting you directly to Dr. Rao's duty surgical resident, Dr. Priya. Please stay on the line."*
* **Required Code Modifications:**
  * `emergency.py`: Add `triage_post_op_symptoms()` with two-tier severity scoring (Critical Emergency vs. Clinical Complication).
  * `agent.py`: Implement escalation state transition: instead of generating general medical advice, trigger `escalate_to_staff(staff_role='intern')`.
  * `schema.sql`: Add `hospital_staff` table linking senior consultants to junior residents/interns and tracking real-time duty status.

---

### Feature 3: Zero-Hallucination Prescription Reader & Historical Records
* **UX Problem & Impact:** General-purpose LLMs hallucinate dosages or instruct patients to take drugs off-label. Patients frequently misplace paper prescriptions and call asking for instructions.
* **Experience Example:**
  * **Patient:** *"Can I take my blood pressure tablet after eating? Also, what did my kidney test show last month?"*
  * **Agent:** *"Please state your registered 10-digit mobile number or Prescription ID."*
  * **Patient:** *"Rx-88219."*
  * **Agent:** *"Verified. According to prescription #Rx-88219 issued by Dr. K. Sharma on August 12: 'Telmisartan 40mg — 1 tablet daily in the morning after breakfast.' Regarding your kidney function test: On August 15, your Serum Creatinine was 0.9 mg/dL, which is within the normal range. I have emailed the certified PDF of this report to your registered email."*
* **Required Code Modifications:**
  * `normalize.py`: Implement `parse_fuzzy_date_window(query_str)` using `dateparser` to resolve natural language like "last month", "around mid-August" into SQL date intervals.
  * `db.py`: Add `fetch_verified_prescription(rx_id, patient_id)` and `search_medical_records(patient_id, test_name, date_range)`.
  * `agent.py`: Enforce strict extractive prompt wrappers: forbid generative answers on medication dosages; force the model to output verbatim database strings.

---

### Feature 4: Autonomous Diagnostic Lab Ingestion & Panic-Value Alerting
* **UX Problem & Impact:** Critical lab results (e.g., severe hypokalemia, critically low platelets) often sit unread in diagnostic databases until the doctor manually reviews them hours later.
* **Experience Example:**
  1. System processes incoming lab webhook at 14:15: Patient Ramesh Gupta, Serum Potassium: 2.3 mmol/L (Critical Low < 2.5).
  2. System triggers **Path A (Panic Alert)**: Automatically rings Dr. Verma's duty intern over WebRTC/VoIP: *"Critical Alert: Patient Ramesh Gupta Potassium is 2.3. Requires immediate cardiology evaluation."*
  3. System sends high-priority SMS to the attending physician.
* **Required Code Modifications:**
  * `schema.sql`: Add `lab_reports` table with `is_critical` flag and reference ranges.
  * `db.py`: Add `ingest_lab_result()` with trigger conditions evaluating `value < critical_low OR value > critical_high`.
  * `pipeline.py`: Add background task runner alerting the resident via WebSockets or email immediately upon panic condition detection.

---

### Feature 5: Operational Hospital Enhancements
* **Live OPD Token Tracker:** Computes real-time queue velocity (`current_token`, `average_duration_mins`) and advises callers on optimal arrival times to prevent waiting room congestion.
* **Insurance & TPA Cashless Desk:** Verifies whether an insurer (e.g., Star Health, HDFC Ergo, CGHS) has an active cashless empanelment for specified procedures and reads pre-authorization requirements.
* **Pre-Procedure NPO (Fasting) Outreach:** Automated outbound check-in 24 hours prior to surgeries/endoscopies verifying strict fasting adherence and blood-thinner discontinuation.

---

## 3. Database Schema Upgrades (`schema.sql`)

Append the following tables to `schema.sql` to support the multi-agent workflows:

```sql
-- 1. Hospital Staff Hierarchy and Duty Roster
CREATE TABLE IF NOT EXISTS hospital_staff (
    staff_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT CHECK(role IN ('consultant', 'resident', 'intern', 'nurse')) NOT NULL,
    department TEXT NOT NULL,
    supervisor_id INTEGER REFERENCES hospital_staff(staff_id),
    phone TEXT NOT NULL UNIQUE,
    is_on_duty BOOLEAN DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. Physician Practice Preferences & Alert Routing
CREATE TABLE IF NOT EXISTS doctor_preferences (
    doctor_id INTEGER PRIMARY KEY REFERENCES hospital_staff(staff_id),
    alert_mode TEXT DEFAULT 'end_of_day' CHECK(alert_mode IN ('immediate_call', 'end_of_day')),
    assigned_intern_id INTEGER REFERENCES hospital_staff(staff_id),
    avg_consult_time_mins INTEGER DEFAULT 10
);

-- 3. OPD Real-Time Queue & Delay Management
CREATE TABLE IF NOT EXISTS opd_queues (
    queue_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id INTEGER NOT NULL REFERENCES hospital_staff(staff_id),
    schedule_date DATE NOT NULL,
    current_token_serving INTEGER DEFAULT 0,
    active_delay_minutes INTEGER DEFAULT 0,
    status TEXT DEFAULT 'running' CHECK(status IN ('running', 'paused', 'completed')),
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 4. Prescriptions & Verbatim Dosage Guidelines
CREATE TABLE IF NOT EXISTS patient_prescriptions (
    prescription_id TEXT PRIMARY KEY, -- e.g., RX-9042
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    doctor_id INTEGER NOT NULL REFERENCES hospital_staff(staff_id),
    medication_name TEXT NOT NULL,
    dosage_instructions TEXT NOT NULL, -- Strict verbatim string
    dietary_advice TEXT,
    issued_date DATE NOT NULL,
    valid_until DATE NOT NULL
);

-- 5. Diagnostic Reports with Panic-Value Limits
CREATE TABLE IF NOT EXISTS medical_reports (
    report_id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    doctor_id INTEGER NOT NULL REFERENCES hospital_staff(staff_id),
    test_name TEXT NOT NULL,
    result_value REAL NOT NULL,
    unit TEXT NOT NULL,
    normal_min REAL,
    normal_max REAL,
    critical_low REAL,
    critical_high REAL,
    is_critical BOOLEAN DEFAULT 0,
    report_pdf_url TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 6. Post-Consultation Clinical Queries & Escalations
CREATE TABLE IF NOT EXISTS post_visit_escalations (
    escalation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    doctor_id INTEGER NOT NULL REFERENCES hospital_staff(staff_id),
    assigned_staff_id INTEGER REFERENCES hospital_staff(staff_id),
    symptoms_reported TEXT NOT NULL,
    urgency_tier TEXT CHECK(urgency_tier IN ('low', 'moderate', 'emergency')) NOT NULL,
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending', 'connected', 'resolved')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_prescriptions_patient ON patient_prescriptions(patient_id);
CREATE INDEX IF NOT EXISTS idx_reports_patient_date ON medical_reports(patient_id, created_at);
CREATE INDEX IF NOT EXISTS idx_opd_queues_lookup ON opd_queues(doctor_id, schedule_date);
```

---

## 4. Mobile WebRTC / WebSocket Calling Implementation

To make the agent callable from an Indian mobile device without recurring telecom carriage charges or virtual number fees, replace local microphone scripts (`mic_test.py`, `check_audio_devices.py`) with a full-duplex WebRTC/WebSocket audio streaming engine.

```text
┌────────────────────────┐                   ┌────────────────────────┐
│ Mobile PWA (iOS/Droid) │                   │  FastAPI Audio Server  │
└───────────┬────────────┘                   └───────────┬────────────┘
            │                                            │
            │ 1. Tap "Call Doctor Desk" (Unlock Audio)   │
            ├───────────────────────────────────────────>│
            │ 2. WebSocket Handshake (/ws/call)          │
            │<══════════════════════════════════════════>│
            │                                            │
            │ 3. Send 16kHz Float32/PCM Audio Chunks     │
            │───────────────────────────────────────────>│
            │                                            │──> VAD (Silero)
            │                                            │──> STT Engine
            │                                            │──> LangGraph MAS
            │                                            │──> TTS (Rime/Cartesia)
            │ 4. Stream Raw Audio Buffers Back           │
            │<───────────────────────────────────────────│
            │                                            │
            │ 5. Caller Interrupts (Barge-in detected)   │
            │──── JSON: {"event": "interrupt"} ─────────>│
            │                                            │──> Cancel pending TTS
```

### 1. Server Gateway Implementation (`server.py`)
This script lives alongside `pipeline.py` and bridges network audio into the agent graph:

```python
import asyncio
import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from graph import app as agent_graph  # Compiled LangGraph workflow

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
async def serve_pwa():
    return FileResponse("static/index.html")

@app.websocket("/ws/call")
async def handle_voice_call(websocket: WebSocket):
    await websocket.accept()
    session_state = {
        "caller_id": None,
        "history": [],
        "active_speaker": False
    }
    
    try:
        while True:
            message = await websocket.receive()
            
            # Handle binary audio frame from mobile microphone
            if "bytes" in message:
                pcm_data = message["bytes"]
                # 1. Feed into Voice Activity Detection (VAD)
                # 2. On Speech End -> Pass complete buffer to STT
                # 3. transcript = await speech_to_text(pcm_data)
                # 4. response = await agent_graph.ainvoke({"input": transcript, "state": session_state})
                # 5. audio_out = await text_to_speech(response["output"])
                # 6. await websocket.send_bytes(audio_out)
                pass
                
            # Handle JSON signaling (e.g., Barge-in / Interruptions)
            elif "text" in message:
                event = json.loads(message["text"])
                if event.get("type") == "interrupt":
                    # Instantly stop active TTS audio playback buffer
                    session_state["active_speaker"] = False
                    
    except WebSocketDisconnect:
        pass
```

---

### 2. Mobile PWA Dialer Client (`static/index.html`)

```html
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>Hospital Voice Desk</title>
    <link rel="manifest" href="/static/manifest.json">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; background: #0f172a; color: #fff; display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100vh; margin: 0; }
        .avatar { width: 130px; height: 130px; border-radius: 50%; background: #1e293b; display: flex; align-items: center; justify-content: center; font-size: 48px; margin-bottom: 24px; border: 3px solid #38bdf8; box-shadow: 0 0 20px rgba(56,189,248,0.3); }
        .btn { padding: 18px 48px; border-radius: 40px; font-size: 18px; font-weight: 600; border: none; cursor: pointer; transition: 0.2s; }
        .call-btn { background: #22c55e; color: #fff; }
        .hangup-btn { background: #ef4444; color: #fff; display: none; }
        .status { margin-top: 20px; font-size: 14px; color: #94a3b8; }
    </style>
</head>
<body>
    <div class="avatar">🏥</div>
    <h2 id="agent-label">Hospital Clinical Desk</h2>
    <button id="action-btn" class="btn call-btn">Connect Call</button>
    <p id="call-status" class="status">Ready to call</p>

    <script>
        let ws, audioCtx, micStream, processor;
        const btn = document.getElementById("action-btn");
        const status = document.getElementById("call-status");

        btn.onclick = async () => {
            if (btn.classList.contains("call-btn")) {
                // Must unlock AudioContext directly inside click listener for mobile Safari/Chrome
                audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
                await audioCtx.resume();
                
                // Acquire echo-cancelled microphone stream
                micStream = await navigator.mediaDevices.getUserMedia({
                    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
                });

                // Acquire screen wake lock so phone doesn't sleep during call
                if ('wakeLock' in navigator) { await navigator.wakeLock.request('screen'); }

                const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
                ws = new WebSocket(`${protocol}//${window.location.host}/ws/call`);
                ws.binaryType = "arraybuffer";

                ws.onopen = () => {
                    status.innerText = "Call Connected. Speak normally...";
                    btn.innerText = "End Call";
                    btn.className = "btn hangup-btn";
                    btn.style.display = "block";
                    startAudioStreaming();
                };

                ws.onmessage = async (event) => {
                    if (event.data instanceof ArrayBuffer) {
                        // Play incoming speech bytes directly through phone earpiece/speaker
                        const audioBuffer = await audioCtx.decodeAudioData(event.data);
                        const source = audioCtx.createBufferSource();
                        source.buffer = audioBuffer;
                        source.connect(audioCtx.destination);
                        source.start();
                    }
                };
            } else {
                cleanupCall();
            }
        };

        function startAudioStreaming() {
            const source = audioCtx.createMediaStreamSource(micStream);
            processor = audioCtx.createScriptProcessor(4096, 1, 1);
            source.connect(processor);
            processor.connect(audioCtx.destination);
            
            processor.onaudioprocess = (e) => {
                if (ws && ws.readyState === WebSocket.OPEN) {
                    const inputData = e.inputBuffer.getChannelData(0);
                    // Convert Float32 to Int16 PCM array
                    const pcm16 = new Int16Array(inputData.length);
                    for (let i = 0; i < inputData.length; i++) {
                        pcm16[i] = Math.max(-1, Math.min(1, inputData[i])) * 0x7FFF;
                    }
                    ws.send(pcm16.buffer);
                }
            };
        }

        function cleanupCall() {
            if (ws) ws.close();
            if (micStream) micStream.getTracks().forEach(t => t.stop());
            if (audioCtx) audioCtx.close();
            btn.innerText = "Connect Call";
            btn.className = "btn call-btn";
            status.innerText = "Call Ended";
        }
    </script>
</body>
</html>
```

---

### 3. PWA Web Manifest (`static/manifest.json`)
Allows callers to tap "Add to Home Screen" on their mobile device to launch the application full-screen with native app chrome:

```json
{
  "name": "Hospital Voice Desk",
  "short_name": "ClinicDesk",
  "start_url": "/",
  "display": "standalone",
  "background_color": "#0f172a",
  "theme_color": "#0f172a",
  "orientation": "portrait",
  "icons": [
    {
      "src": "/static/icon-192.png",
      "sizes": "192x192",
      "type": "image/png"
    },
    {
      "src": "/static/icon-512.png",
      "sizes": "512x512",
      "type": "image/png"
    }
  ]
}
```

---

## 5. Production AWS Deployment (Direct Link, Zero-Cost SSL)

To bypass temporary ngrok tunnels while adhering to strict mobile browser policies requiring an encrypted origin (`https://` and `wss://`) for microphone activation, deploy directly to an AWS EC2 instance configured with Caddy Server.

### Step 1: Launch Virtual Machine
* Launch an Ubuntu 24.04 LTS instance on AWS EC2 (Instance type: `t4g.small` or `t3.micro`).
* Under **Security Group Rules**, expose:
  * **Port 22** (SSH)
  * **Port 80** (HTTP challenge verification)
  * **Port 443** (HTTPS & WSS WebSockets)

### Step 2: Configure Free Dynamic Domain (DuckDNS)
1. Navigate to `duckdns.org`, log in, and register a free subdomain (e.g., `hospital-desk.duckdns.org`).
2. Map the domain's **A Record** to your AWS EC2 Public IPv4 address.

### Step 3: Server Provisioning & Automated SSL (Caddy)
SSH into your AWS instance and install dependencies:

```bash
# Update packages
sudo apt update && sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl python3-pip git

# Install Caddy Server (Automates Let's Encrypt SSL generation & auto-renewal)
curl -1sLf '[https://dl.cloudsmith.io/public/caddy/stable/gpg.key](https://dl.cloudsmith.io/public/caddy/stable/gpg.key)' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf '[https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt](https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt)' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install caddy -y

# Clone repo & install environment
cd /home/ubuntu
git clone <your-repo-url> DATAFORGE
cd DATAFORGE
pip install -r requirements.txt fastapi uvicorn websockets
```

### Step 4: Configure Automatic HTTPS Reverse Proxy
Replace `/etc/caddy/Caddyfile` with:

```caddy
hospital-desk.duckdns.org {
    reverse_proxy localhost:8000
}
```

Reload Caddy:
```bash
sudo systemctl reload caddy
```

### Step 5: Run the Voice Service
Run your FastAPI service in the background:

```bash
nohup uvicorn server:app --host 127.0.0.1 --port 8000 --workers 2 > app.log 2>&1 &
```

1. Navigate to `https://hospital-desk.duckdns.org` on any smartphone (iOS Safari or Android Chrome).
2. Click **"Add to Home Screen"**.
3. Tap the app icon to initiate end-to-end encrypted, low-latency duplex voice calls directly to your DATAFORGE clinical multi-agent backend without incurring telecom carrier fees.