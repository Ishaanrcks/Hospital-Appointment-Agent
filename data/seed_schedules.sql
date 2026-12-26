-- Default doctor availability: every ACTIVE doctor is available
--   Monday–Friday  at  09:00, 10:00, 11:00, 14:00, 15:00, 16:00
--
-- Load AFTER your doctors are in the database:
--   python load_seed_file.py data/seed_schedules.sql
-- Idempotent (ON CONFLICT DO NOTHING) — safe to re-run. Edit the weekday /
-- time lists below, or add per-doctor rows, to change the schedule.

INSERT INTO doctor_schedules (doctor_id, weekday, slot_time, duration_min, active)
SELECT d.doctor_id, wd.weekday, t.slot_time, 30, 1
FROM doctors d
CROSS JOIN (
    SELECT 0 AS weekday UNION ALL SELECT 1 UNION ALL SELECT 2
    UNION ALL SELECT 3 UNION ALL SELECT 4            -- 0=Mon .. 4=Fri
) wd
CROSS JOIN (
    SELECT '09:00' AS slot_time UNION ALL SELECT '10:00' UNION ALL SELECT '11:00'
    UNION ALL SELECT '14:00' UNION ALL SELECT '15:00' UNION ALL SELECT '16:00'
) t
WHERE d.active = 1
ON CONFLICT (doctor_id, weekday, slot_time) DO NOTHING;
