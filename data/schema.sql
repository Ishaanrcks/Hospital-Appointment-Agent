-- ============================================================================
--  City Hospital voice-agent database — SCHEMA ONLY (no data)
-- ============================================================================
--  Every object is "CREATE ... IF NOT EXISTS" so this script is idempotent:
--  running it repeatedly never drops data and never duplicates anything.
--
--  Conventions
--    * dates      : TEXT 'YYYY-MM-DD'
--    * timestamps : TEXT 'YYYY-MM-DD HH:MM:SS'  (SQLite CURRENT_TIMESTAMP, UTC)
--    * booleans   : INTEGER 0/1
--    * money      : REAL (synthetic data only — no real currency precision needs)
--
--  Design rules enforced here (see project brief):
--    * a phone number is only a lookup HINT  -> patient_phones is many-to-many
--    * identity is name + date_of_birth      -> index on patients(full_name,dob)
--    * doctor availability is a recurring weekly template -> doctor_schedules
--    * double-booking is impossible          -> partial UNIQUE index on
--        appointments(doctor_id, appt_date, appt_time) for live rows
--    * bed vacancy is a COUNT, never stored   -> v_bed_availability
--    * a result is only readable if reviewed and not critical -> v_releasable_results
--    * caller health claims never touch clinical tables -> patient_facts only
--    * rolling profile is overwritten, history kept -> trg_patient_profile_history
--    * light non-clinical facts can attach to an unverified caller
--        -> patient_facts / patient_profile allow (patient_id XOR/AND phone)
--    * past-call search is FTS5, no vectors  -> call_turns_fts + sync triggers
-- ============================================================================

PRAGMA foreign_keys = ON;


-- ===========================================================================
--  1. REFERENCE / LOOKUP TABLES
-- ===========================================================================

CREATE TABLE IF NOT EXISTS departments (
    department_id     INTEGER PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    floor             TEXT,
    phone_extension   TEXT
);

CREATE TABLE IF NOT EXISTS insurance_providers (
    provider_id       INTEGER PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    phone             TEXT,
    claims_address    TEXT
);

CREATE TABLE IF NOT EXISTS test_catalog (
    test_code         TEXT PRIMARY KEY,          -- 'CBC', 'HBA1C', 'LIPID'
    name              TEXT NOT NULL,
    specimen          TEXT,                      -- 'blood', 'urine'
    unit              TEXT,                      -- 'mg/dL', '%'
    normal_low        REAL,
    normal_high       REAL,
    turnaround_hours  INTEGER
);

CREATE TABLE IF NOT EXISTS wards (
    ward_id           INTEGER PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,      -- 'ICU', 'General A'
    department_id     INTEGER REFERENCES departments(department_id),
    floor             TEXT
);


-- ===========================================================================
--  2. PEOPLE
-- ===========================================================================

CREATE TABLE IF NOT EXISTS doctors (
    doctor_id         INTEGER PRIMARY KEY,
    full_name         TEXT NOT NULL,             -- 'Dr. Patel'
    department_id     INTEGER REFERENCES departments(department_id),
    specialty         TEXT,
    active            INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1))
);
CREATE INDEX IF NOT EXISTS ix_doctors_name ON doctors(full_name);

CREATE TABLE IF NOT EXISTS patients (
    patient_id          INTEGER PRIMARY KEY,
    mrn                 TEXT UNIQUE,             -- human-facing medical record number
    full_name           TEXT NOT NULL,
    date_of_birth       TEXT NOT NULL,          -- 'YYYY-MM-DD'
    preferred_language  TEXT NOT NULL DEFAULT 'English',
    gender              TEXT,
    email               TEXT,
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- identity verification lookup: name + date of birth
CREATE INDEX IF NOT EXISTS ix_patients_name_dob ON patients(full_name, date_of_birth);


-- ===========================================================================
--  3. CALL SESSION TABLES  (created before things that reference call_id)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS call_logs (
    call_id              TEXT PRIMARY KEY,       -- random UUID, made when a call starts
    caller_phone         TEXT,                   -- lookup hint only
    patient_id           INTEGER REFERENCES patients(patient_id),
    verified             INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0,1)),
    verification_method  TEXT,                   -- 'name_dob'
    language             TEXT NOT NULL DEFAULT 'English',
    started_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ended_at             TEXT,
    end_reason           TEXT,                   -- 'caller_hung_up','agent_shutdown','error'
    turn_count           INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_call_logs_patient ON call_logs(patient_id, started_at);
CREATE INDEX IF NOT EXISTS ix_call_logs_phone   ON call_logs(caller_phone);

CREATE TABLE IF NOT EXISTS call_turns (
    turn_id          INTEGER PRIMARY KEY,
    call_id          TEXT NOT NULL REFERENCES call_logs(call_id) ON DELETE CASCADE,
    turn_index       INTEGER NOT NULL,           -- 0,1,2,... order within the call
    speaker          TEXT NOT NULL CHECK (speaker IN ('caller','agent','system')),
    transcript       TEXT NOT NULL DEFAULT '',
    intent           TEXT,                       -- detected intent label (nullable)
    was_interrupted  INTEGER NOT NULL DEFAULT 0 CHECK (was_interrupted IN (0,1)),
    latency_ms       INTEGER,                    -- caller-speech-end -> first agent audio
    started_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (call_id, turn_index)
);
CREATE INDEX IF NOT EXISTS ix_call_turns_call ON call_turns(call_id, turn_index);

CREATE TABLE IF NOT EXISTS call_tool_calls (
    tool_call_id     INTEGER PRIMARY KEY,
    call_id          TEXT NOT NULL REFERENCES call_logs(call_id) ON DELETE CASCADE,
    turn_id          INTEGER REFERENCES call_turns(turn_id),
    tool_name        TEXT NOT NULL,              -- 'check_availability','web_search','book_slot'
    arguments_json   TEXT,
    result_json      TEXT,
    success          INTEGER NOT NULL DEFAULT 1 CHECK (success IN (0,1)),
    error            TEXT,
    duration_ms      INTEGER,
    called_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_call_tool_calls_call ON call_tool_calls(call_id);

CREATE TABLE IF NOT EXISTS call_summaries (
    summary_id       INTEGER PRIMARY KEY,
    call_id          TEXT NOT NULL UNIQUE REFERENCES call_logs(call_id) ON DELETE CASCADE,
    patient_id       INTEGER REFERENCES patients(patient_id),
    summary          TEXT NOT NULL,              -- 2-3 sentences
    topics           TEXT,                       -- JSON list or comma string
    outcome          TEXT,                       -- 'appointment booked', 'info given', ...
    created_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_call_summaries_patient ON call_summaries(patient_id, created_at);


-- ===========================================================================
--  4. SCHEDULING
-- ===========================================================================

-- A doctor's availability is a RECURRING WEEKLY TEMPLATE, not calendar rows:
-- one row = "this doctor is available at this time every <weekday>". Concrete
-- free slots for a given date are computed by db.find_open_slots() as
-- (template for the next N days) minus (appointments already booked).
CREATE TABLE IF NOT EXISTS doctor_schedules (
    schedule_id      INTEGER PRIMARY KEY,
    doctor_id        INTEGER NOT NULL REFERENCES doctors(doctor_id) ON DELETE CASCADE,
    weekday          INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),  -- 0=Mon .. 6=Sun
    slot_time        TEXT NOT NULL,              -- 'HH:MM' 24-hour canonical
    duration_min     INTEGER NOT NULL DEFAULT 30,
    active           INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    UNIQUE (doctor_id, weekday, slot_time)
);
CREATE INDEX IF NOT EXISTS ix_doctor_schedules_lookup
    ON doctor_schedules(weekday, active, doctor_id);

CREATE TABLE IF NOT EXISTS appointments (
    appointment_id   INTEGER PRIMARY KEY,
    patient_id       INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    doctor_id        INTEGER NOT NULL REFERENCES doctors(doctor_id),
    appt_date        TEXT NOT NULL,              -- 'YYYY-MM-DD'
    appt_time        TEXT NOT NULL,              -- 'HH:MM' 24-hour canonical
    status           TEXT NOT NULL DEFAULT 'booked'
                     CHECK (status IN ('booked','completed','cancelled','no-show')),
    reason           TEXT,
    booked_via       TEXT,                       -- 'voice-agent','front-desk','web'
    booked_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cancelled_at     TEXT,
    call_id          TEXT REFERENCES call_logs(call_id),  -- which call booked it (nullable)
    confirmation_sent_at TEXT                             -- when the confirmation email went out
);
CREATE INDEX IF NOT EXISTS ix_appointments_patient ON appointments(patient_id, status);
CREATE INDEX IF NOT EXISTS ix_appointments_doctor  ON appointments(doctor_id, appt_date, status);
-- the database itself makes double-booking impossible: at most one LIVE
-- appointment per (doctor, date, time). Cancelled / no-show rows are excluded
-- by the partial index, so a freed time can be re-booked.
CREATE UNIQUE INDEX IF NOT EXISTS ux_appointments_slot
    ON appointments(doctor_id, appt_date, appt_time)
    WHERE status IN ('booked','completed');


-- ===========================================================================
--  5. CLINICAL  (staff-entered only — no write path from the call flow)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS allergies (
    allergy_id       INTEGER PRIMARY KEY,
    patient_id       INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    substance        TEXT NOT NULL,
    reaction         TEXT,
    severity         TEXT CHECK (severity IS NULL OR
                     severity IN ('mild','moderate','severe','life-threatening')),
    noted_date       TEXT
);
CREATE INDEX IF NOT EXISTS ix_allergies_patient ON allergies(patient_id);

CREATE TABLE IF NOT EXISTS conditions (
    condition_id     INTEGER PRIMARY KEY,
    patient_id       INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    name             TEXT NOT NULL,
    icd10_code       TEXT,
    status           TEXT NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active','resolved','in remission')),
    onset_date       TEXT,
    noted_by         TEXT,
    noted_date       TEXT
);
CREATE INDEX IF NOT EXISTS ix_conditions_patient ON conditions(patient_id, status);

CREATE TABLE IF NOT EXISTS prescriptions (
    prescription_id       INTEGER PRIMARY KEY,
    patient_id            INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    drug_name             TEXT NOT NULL,
    dose                  TEXT,                  -- '25 mg'
    frequency             TEXT,                  -- 'once daily'
    route                 TEXT,                  -- 'oral'
    prescribing_doctor_id INTEGER REFERENCES doctors(doctor_id),
    start_date            TEXT,
    end_date              TEXT,                  -- NULL = ongoing
    refills_remaining     INTEGER NOT NULL DEFAULT 0,
    last_filled_date      TEXT,
    status                TEXT NOT NULL DEFAULT 'active'
                          CHECK (status IN ('active','discontinued','completed')),
    refill_requested      INTEGER NOT NULL DEFAULT 0 CHECK (refill_requested IN (0,1)),
    refill_requested_at   TEXT
);
CREATE INDEX IF NOT EXISTS ix_prescriptions_patient ON prescriptions(patient_id, status);


-- ===========================================================================
--  6. INSURANCE
-- ===========================================================================

CREATE TABLE IF NOT EXISTS patient_insurance (
    patient_insurance_id INTEGER PRIMARY KEY,
    patient_id           INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    provider_id          INTEGER NOT NULL REFERENCES insurance_providers(provider_id),
    member_id            TEXT NOT NULL,
    group_number         TEXT,
    plan_name            TEXT,
    coverage_start       TEXT,
    coverage_end         TEXT,
    is_primary           INTEGER NOT NULL DEFAULT 1 CHECK (is_primary IN (0,1))
);
CREATE INDEX IF NOT EXISTS ix_patient_insurance_patient ON patient_insurance(patient_id);


-- ===========================================================================
--  7. INTAKE
-- ===========================================================================

CREATE TABLE IF NOT EXISTS intake_forms (
    intake_id             INTEGER PRIMARY KEY,
    patient_id            INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    appointment_id        INTEGER REFERENCES appointments(appointment_id),
    call_id               TEXT REFERENCES call_logs(call_id),
    reason_for_visit      TEXT,
    pain_level            TEXT,                  -- kept as free text ("about a six")
    allergies_reported    TEXT,
    current_medications   TEXT,
    insurance_id_provided TEXT,
    raw_answers_json      TEXT,                  -- full answer dict as JSON, forward-compatible
    submitted_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_intake_forms_patient ON intake_forms(patient_id);


-- ===========================================================================
--  8. LAB TESTS
-- ===========================================================================

CREATE TABLE IF NOT EXISTS condition_test_map (
    map_id           INTEGER PRIMARY KEY,
    condition_name   TEXT NOT NULL,              -- loose match against conditions.name
    test_code        TEXT NOT NULL REFERENCES test_catalog(test_code),
    UNIQUE (condition_name, test_code)
);

CREATE TABLE IF NOT EXISTS test_orders (
    order_id             INTEGER PRIMARY KEY,
    patient_id           INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    test_code            TEXT NOT NULL REFERENCES test_catalog(test_code),
    ordering_doctor_id   INTEGER REFERENCES doctors(doctor_id),
    ordered_date         TEXT,
    collected_date       TEXT,
    resulted_date        TEXT,
    result_value         REAL,
    result_text          TEXT,                   -- for non-numeric results
    abnormal_flag        TEXT CHECK (abnormal_flag IS NULL OR
                         abnormal_flag IN ('normal','low','high','critical')),
    is_critical          INTEGER NOT NULL DEFAULT 0 CHECK (is_critical IN (0,1)),
    doctor_reviewed      INTEGER NOT NULL DEFAULT 0 CHECK (doctor_reviewed IN (0,1)),
    reviewed_by_doctor_id INTEGER REFERENCES doctors(doctor_id),
    reviewed_date        TEXT,
    status               TEXT NOT NULL DEFAULT 'ordered'
                         CHECK (status IN ('ordered','collected','resulted','reviewed','cancelled'))
);
CREATE INDEX IF NOT EXISTS ix_test_orders_patient ON test_orders(patient_id, status);


-- ===========================================================================
--  9. BILLING
-- ===========================================================================

CREATE TABLE IF NOT EXISTS bills (
    bill_id          INTEGER PRIMARY KEY,
    patient_id       INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    appointment_id   INTEGER REFERENCES appointments(appointment_id),
    bill_date        TEXT NOT NULL,
    due_date         TEXT,
    total_amount     REAL NOT NULL DEFAULT 0,    -- denormalized; v_outstanding_balance re-derives from items
    status           TEXT NOT NULL DEFAULT 'open'
                     CHECK (status IN ('open','paid','partially-paid','void','in-collections'))
);
CREATE INDEX IF NOT EXISTS ix_bills_patient ON bills(patient_id, status);

CREATE TABLE IF NOT EXISTS bill_items (
    item_id          INTEGER PRIMARY KEY,
    bill_id          INTEGER NOT NULL REFERENCES bills(bill_id) ON DELETE CASCADE,
    description      TEXT NOT NULL,
    cpt_code         TEXT,
    quantity         INTEGER NOT NULL DEFAULT 1,
    unit_price       REAL NOT NULL DEFAULT 0,
    amount           REAL NOT NULL DEFAULT 0     -- quantity * unit_price
);
CREATE INDEX IF NOT EXISTS ix_bill_items_bill ON bill_items(bill_id);

CREATE TABLE IF NOT EXISTS payments (
    payment_id       INTEGER PRIMARY KEY,
    bill_id          INTEGER NOT NULL REFERENCES bills(bill_id) ON DELETE CASCADE,
    amount           REAL NOT NULL,
    method           TEXT CHECK (method IS NULL OR
                     method IN ('card','cash','cheque','insurance','online','other')),
    paid_date        TEXT NOT NULL,
    reference        TEXT
);
CREATE INDEX IF NOT EXISTS ix_payments_bill ON payments(bill_id);


-- ===========================================================================
-- 10. CAPACITY
-- ===========================================================================

CREATE TABLE IF NOT EXISTS beds (
    bed_id           INTEGER PRIMARY KEY,
    ward_id          INTEGER NOT NULL REFERENCES wards(ward_id) ON DELETE CASCADE,
    bed_label        TEXT NOT NULL,              -- 'ICU-04'
    status           TEXT NOT NULL DEFAULT 'vacant'
                     CHECK (status IN ('vacant','occupied','cleaning','out-of-service')),
    UNIQUE (ward_id, bed_label)
);
CREATE INDEX IF NOT EXISTS ix_beds_ward_status ON beds(ward_id, status);


-- ===========================================================================
-- 11. EMERGENCY
-- ===========================================================================

CREATE TABLE IF NOT EXISTS emergency_cases (
    case_id             INTEGER PRIMARY KEY,
    call_id             TEXT REFERENCES call_logs(call_id),
    patient_id          INTEGER REFERENCES patients(patient_id),   -- NULLABLE: family / unverified callers
    caller_phone        TEXT,
    level               INTEGER NOT NULL CHECK (level IN (1,2)),
    trigger_keyword     TEXT,
    transcript_excerpt  TEXT,
    action_advised      TEXT,                    -- what the agent told them to do
    detected_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_emergency_cases_time ON emergency_cases(detected_at);


-- ===========================================================================
-- 12. PHONE  (many-to-many: one phone can belong to several patients)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS patient_phones (
    phone_id         INTEGER PRIMARY KEY,
    patient_id       INTEGER NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    phone_number     TEXT NOT NULL,              -- normalized digits
    label            TEXT,                       -- 'mobile','home','family'
    is_primary       INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0,1)),
    UNIQUE (patient_id, phone_number)
);
CREATE INDEX IF NOT EXISTS ix_patient_phones_number ON patient_phones(phone_number);


-- ===========================================================================
-- 13. MEMORY — layer 2 (rolling profile) and layer 3 (facts)
-- ===========================================================================
--  Both allow a nullable patient_id AND a nullable phone so that light,
--  non-clinical facts can be attached to a caller who has NOT yet verified.
--  db.py must refuse to return/write anything clinical for a phone-only
--  (unverified) caller.

CREATE TABLE IF NOT EXISTS patient_profile (
    profile_id          INTEGER PRIMARY KEY,
    patient_id          INTEGER REFERENCES patients(patient_id) ON DELETE CASCADE,
    phone               TEXT,
    profile_text        TEXT NOT NULL,           -- <= 150 words, OVERWRITTEN each call
    word_count          INTEGER NOT NULL DEFAULT 0,
    updated_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by_call_id  TEXT REFERENCES call_logs(call_id),
    CHECK (patient_id IS NOT NULL OR phone IS NOT NULL)
);
-- one profile per patient, and one per phone-only caller
CREATE UNIQUE INDEX IF NOT EXISTS ux_patient_profile_patient
    ON patient_profile(patient_id) WHERE patient_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_patient_profile_phone
    ON patient_profile(phone) WHERE phone IS NOT NULL AND patient_id IS NULL;

CREATE TABLE IF NOT EXISTS patient_profile_history (
    history_id          INTEGER PRIMARY KEY,
    patient_id          INTEGER REFERENCES patients(patient_id) ON DELETE CASCADE,
    phone               TEXT,
    profile_text        TEXT NOT NULL,
    word_count          INTEGER,
    valid_from          TEXT NOT NULL,           -- when this version was written
    valid_to            TEXT NOT NULL,           -- when it was replaced
    replaced_by_call_id TEXT
);
CREATE INDEX IF NOT EXISTS ix_profile_history_patient ON patient_profile_history(patient_id, valid_to);

CREATE TABLE IF NOT EXISTS patient_facts (
    fact_id            INTEGER PRIMARY KEY,
    patient_id         INTEGER REFERENCES patients(patient_id) ON DELETE CASCADE,
    phone              TEXT,
    fact_text          TEXT NOT NULL,
    fact_key           TEXT,                     -- optional slot: 'preferred_pharmacy', 'mobility'
    is_clinical        INTEGER NOT NULL DEFAULT 0 CHECK (is_clinical IN (0,1)),
    confirmed_by_staff INTEGER NOT NULL DEFAULT 0 CHECK (confirmed_by_staff IN (0,1)),
    source             TEXT NOT NULL DEFAULT 'call' CHECK (source IN ('call','staff')),
    source_call_id     TEXT REFERENCES call_logs(call_id),
    created_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_confirmed_at  TEXT,                     -- for staleness; defaults to created_at in db.py
    superseded         INTEGER NOT NULL DEFAULT 0 CHECK (superseded IN (0,1)),
    CHECK (patient_id IS NOT NULL OR phone IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_patient_facts_patient ON patient_facts(patient_id, is_clinical, superseded);
CREATE INDEX IF NOT EXISTS ix_patient_facts_phone   ON patient_facts(phone, superseded);


-- ===========================================================================
-- 14. VIEWS
-- ===========================================================================

-- phone -> patient(s). Returns MULTIPLE rows for a shared family phone.
CREATE VIEW IF NOT EXISTS v_phone_lookup AS
SELECT pp.phone_number,
       p.patient_id,
       p.mrn,
       p.full_name,
       p.date_of_birth,
       p.preferred_language,
       pp.label,
       pp.is_primary
FROM patient_phones pp
JOIN patients p ON p.patient_id = pp.patient_id;

-- bed vacancy is COUNTED here, never stored as a number anywhere.
CREATE VIEW IF NOT EXISTS v_bed_availability AS
SELECT w.ward_id,
       w.name AS ward_name,
       w.floor,
       COUNT(b.bed_id)                                          AS total_beds,
       SUM(CASE WHEN b.status = 'vacant'   THEN 1 ELSE 0 END)   AS vacant_beds,
       SUM(CASE WHEN b.status = 'occupied' THEN 1 ELSE 0 END)   AS occupied_beds
FROM wards w
LEFT JOIN beds b ON b.ward_id = w.ward_id
GROUP BY w.ward_id, w.name, w.floor;

-- a doctor's recurring weekly availability template, joined to name/department.
-- Concrete free dates are projected from this by db.find_open_slots().
CREATE VIEW IF NOT EXISTS v_doctor_schedule AS
SELECT s.schedule_id,
       s.doctor_id,
       d.full_name AS doctor_name,
       d.specialty,
       dep.name    AS department,
       s.weekday,
       s.slot_time,
       s.duration_min
FROM doctor_schedules s
JOIN doctors d            ON d.doctor_id = s.doctor_id
LEFT JOIN departments dep ON dep.department_id = d.department_id
WHERE s.active = 1 AND d.active = 1;

-- a result may only be read to the patient if the doctor has reviewed it
-- AND it is not critical. Anything else -> agent says the doctor will discuss it.
CREATE VIEW IF NOT EXISTS v_releasable_results AS
SELECT o.order_id,
       o.patient_id,
       o.test_code,
       t.name        AS test_name,
       o.result_value,
       o.result_text,
       t.unit,
       t.normal_low,
       t.normal_high,
       o.abnormal_flag,
       o.resulted_date
FROM test_orders o
JOIN test_catalog t ON t.test_code = o.test_code
WHERE o.resulted_date IS NOT NULL
  AND o.status IN ('resulted','reviewed')
  AND o.doctor_reviewed = 1
  AND o.is_critical = 0
  AND (o.abnormal_flag IS NULL OR o.abnormal_flag <> 'critical');

-- outstanding balance PER BILL, re-derived from line items (falls back to
-- bills.total_amount if a bill has no items). db.py sums these per patient.
CREATE VIEW IF NOT EXISTS v_outstanding_balance AS
SELECT b.bill_id,
       b.patient_id,
       b.bill_date,
       b.due_date,
       b.status,
       COALESCE(NULLIF((SELECT SUM(bi.amount) FROM bill_items bi WHERE bi.bill_id = b.bill_id), 0),
                b.total_amount, 0)                                              AS billed,
       COALESCE((SELECT SUM(pm.amount) FROM payments pm WHERE pm.bill_id = b.bill_id), 0) AS paid,
       COALESCE(NULLIF((SELECT SUM(bi.amount) FROM bill_items bi WHERE bi.bill_id = b.bill_id), 0),
                b.total_amount, 0)
         - COALESCE((SELECT SUM(pm.amount) FROM payments pm WHERE pm.bill_id = b.bill_id), 0) AS balance
FROM bills b
WHERE b.status NOT IN ('void','paid');

-- most recent call summaries per patient (db.py takes recency_rank <= 3).
CREATE VIEW IF NOT EXISTS v_recent_context AS
SELECT cs.patient_id,
       cs.call_id,
       cs.summary,
       cs.outcome,
       cs.topics,
       cs.created_at,
       ROW_NUMBER() OVER (PARTITION BY cs.patient_id ORDER BY cs.created_at DESC, cs.summary_id DESC) AS recency_rank
FROM call_summaries cs;

-- facts the agent MAY assert: not superseded, and either non-clinical OR
-- staff-confirmed. is_stale flags anything not re-confirmed in ~6 months.
CREATE VIEW IF NOT EXISTS v_usable_facts AS
SELECT f.fact_id,
       f.patient_id,
       f.phone,
       f.fact_text,
       f.fact_key,
       f.is_clinical,
       f.confirmed_by_staff,
       f.created_at,
       COALESCE(f.last_confirmed_at, f.created_at) AS as_of,
       CASE WHEN julianday('now') - julianday(COALESCE(f.last_confirmed_at, f.created_at)) > 183
            THEN 1 ELSE 0 END AS is_stale
FROM patient_facts f
WHERE f.superseded = 0
  AND (f.is_clinical = 0 OR f.confirmed_by_staff = 1);

-- clinical claims a caller made that staff have NOT confirmed. The agent
-- must never assert these; they are for staff review only.
CREATE VIEW IF NOT EXISTS v_unconfirmed_clinical_claims AS
SELECT f.fact_id,
       f.patient_id,
       f.phone,
       f.fact_text,
       f.fact_key,
       f.source_call_id,
       f.created_at,
       CASE WHEN julianday('now') - julianday(COALESCE(f.last_confirmed_at, f.created_at)) > 183
            THEN 1 ELSE 0 END AS is_stale
FROM patient_facts f
WHERE f.superseded = 0
  AND f.is_clinical = 1
  AND f.confirmed_by_staff = 0;


-- ===========================================================================
-- 15. FULL-TEXT SEARCH over call transcripts  (FTS5, no vectors)
-- ===========================================================================

CREATE VIRTUAL TABLE IF NOT EXISTS call_turns_fts USING fts5(
    transcript,
    content='call_turns',
    content_rowid='turn_id'
);

CREATE TRIGGER IF NOT EXISTS trg_call_turns_ai AFTER INSERT ON call_turns BEGIN
    INSERT INTO call_turns_fts(rowid, transcript) VALUES (new.turn_id, new.transcript);
END;

CREATE TRIGGER IF NOT EXISTS trg_call_turns_ad AFTER DELETE ON call_turns BEGIN
    INSERT INTO call_turns_fts(call_turns_fts, rowid, transcript)
    VALUES ('delete', old.turn_id, old.transcript);
END;

CREATE TRIGGER IF NOT EXISTS trg_call_turns_au AFTER UPDATE ON call_turns BEGIN
    INSERT INTO call_turns_fts(call_turns_fts, rowid, transcript)
    VALUES ('delete', old.turn_id, old.transcript);
    INSERT INTO call_turns_fts(rowid, transcript) VALUES (new.turn_id, new.transcript);
END;


-- ===========================================================================
-- 16. ROLLING-PROFILE HISTORY  (overwrite, but keep old versions)
-- ===========================================================================

CREATE TRIGGER IF NOT EXISTS trg_patient_profile_history
AFTER UPDATE ON patient_profile
WHEN old.profile_text <> new.profile_text
BEGIN
    INSERT INTO patient_profile_history
        (patient_id, phone, profile_text, word_count, valid_from, valid_to, replaced_by_call_id)
    VALUES
        (old.patient_id, old.phone, old.profile_text, old.word_count,
         old.updated_at, strftime('%Y-%m-%d %H:%M:%S','now'), new.updated_by_call_id);
END;


-- ===========================================================================
-- 17. ESCALATIONS  (human handoff / warm-transfer request)
-- ===========================================================================
--  Logged whenever the agent can't (or shouldn't) handle something itself —
--  caller asked for a person, is frustrated, or has a request outside its
--  scope. There is no telephony layer behind this demo, so an escalation is
--  "note it for staff + hand the caller a direct number," not a live bridge.

CREATE TABLE IF NOT EXISTS escalations (
    escalation_id   INTEGER PRIMARY KEY,
    call_id         TEXT REFERENCES call_logs(call_id),
    patient_id      INTEGER REFERENCES patients(patient_id),      -- nullable: caller may be unverified
    department_id   INTEGER REFERENCES departments(department_id), -- nullable: no department named/found
    reason          TEXT,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','contacted','resolved'))
);
CREATE INDEX IF NOT EXISTS ix_escalations_status ON escalations(status, created_at);

CREATE VIEW IF NOT EXISTS v_pending_escalations AS
SELECT e.escalation_id, e.call_id, e.patient_id, p.full_name AS patient_name,
       d.name AS department_name, d.phone_extension, e.reason, e.created_at
FROM escalations e
LEFT JOIN patients p ON p.patient_id = e.patient_id
LEFT JOIN departments d ON d.department_id = e.department_id
WHERE e.status = 'pending'
ORDER BY e.created_at;
