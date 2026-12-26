
INSERT INTO departments (department_id, name, floor, phone_extension) VALUES (1, 'Cardiology', '2', '2001');
INSERT INTO departments (department_id, name, floor, phone_extension) VALUES (2, 'Orthopaedics', '3', '2002');
INSERT INTO departments (department_id, name, floor, phone_extension) VALUES (3, 'General Medicine', '4', '2003');
INSERT INTO departments (department_id, name, floor, phone_extension) VALUES (4, 'Paediatrics', '5', '2004');
INSERT INTO doctors (doctor_id, full_name, department_id, specialty, active) VALUES (1, 'Dr. Patel', 1, 'Cardiologist', 1);
INSERT INTO doctors (doctor_id, full_name, department_id, specialty, active) VALUES (2, 'Dr. Rao', 2, 'Orthopaedic Surgeon', 1);
INSERT INTO doctors (doctor_id, full_name, department_id, specialty, active) VALUES (3, 'Dr. Singh', 3, 'General Physician', 1);
INSERT INTO doctors (doctor_id, full_name, department_id, specialty, active) VALUES (4, 'Dr. Mehta', 4, 'Internal Medicine', 1);
INSERT INTO doctors (doctor_id, full_name, department_id, specialty, active) VALUES (5, 'Dr. Iyer', 1, 'Paediatric Cardiologist', 1);
INSERT INTO doctors (doctor_id, full_name, department_id, specialty, active) VALUES (6, 'Dr. Kulkarni', 2, 'Orthopaedic Specialist', 1);
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (1, 'MRN-FAKE-0001', 'Rahul Sharma', '1990-08-15', 'Hindi', 'male', 'rahul.fake@example.test', '2026-08-01 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (2, 'MRN-FAKE-0002', 'Priya Patel', '1985-03-22', 'English', 'female', 'priya.fake@example.test', '2026-08-02 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (3, 'MRN-FAKE-0003', 'Amit Singh', '1978-11-07', 'Hindi', 'male', 'amit.fake@example.test', '2026-08-03 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (4, 'MRN-FAKE-0004', 'Sneha Mehta', '1995-06-30', 'English', 'female', 'sneha.fake@example.test', '2026-08-04 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (5, 'MRN-FAKE-0005', 'Arjun Verma', '1988-01-19', 'Hindi', 'male', 'arjun.fake@example.test', '2026-08-05 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (6, 'MRN-FAKE-0006', 'Kavya Nair', '2001-09-12', 'English', 'female', 'kavya.fake@example.test', '2026-08-06 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (7, 'MRN-FAKE-0007', 'Rohan Kapoor', '1972-04-05', 'Hindi', 'male', 'rohan.fake@example.test', '2026-08-07 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (8, 'MRN-FAKE-0008', 'Ananya Desai', '1998-12-21', 'English', 'female', 'ananya.fake@example.test', '2026-08-08 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (9, 'MRN-FAKE-0009', 'Vikram Joshi', '1966-07-14', 'Hindi', 'male', 'vikram.fake@example.test', '2026-08-09 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (10, 'MRN-FAKE-0010', 'Meera Shah', '1992-02-28', 'English', 'female', 'meera.fake@example.test', '2026-08-10 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (11, 'MRN-FAKE-0011', 'Dev Malhotra', '1983-10-03', 'Hindi', 'male', 'dev.fake@example.test', '2026-08-11 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (12, 'MRN-FAKE-0012', 'Ishita Bose', '2004-05-18', 'English', 'female', 'ishita.fake@example.test', '2026-08-12 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (13, 'MRN-FAKE-0013', 'Nikhil Rao', '1975-06-09', 'Telugu', 'male', 'nikhil.fake@example.test', '2026-08-13 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (14, 'MRN-FAKE-0014', 'Pooja Kulkarni', '1990-11-26', 'Marathi', 'female', 'pooja.fake@example.test', '2026-08-14 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (15, 'MRN-FAKE-0015', 'Aditya Menon', '1987-03-16', 'English', 'male', 'aditya.fake@example.test', '2026-08-15 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (16, 'MRN-FAKE-0016', 'Tanya Gupta', '1999-08-02', 'Hindi', 'female', 'tanya.fake@example.test', '2026-08-16 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (17, 'MRN-FAKE-0017', 'Manav Bhatia', '2012-01-07', 'English', 'male', 'manav.fake@example.test', '2026-08-17 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (18, 'MRN-FAKE-0018', 'Diya Fernandes', '2016-09-29', 'English', 'female', 'diya.fake@example.test', '2026-08-18 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (19, 'MRN-FAKE-0019', 'Kabir Ali', '1981-12-11', 'Hindi', 'male', 'kabir.fake@example.test', '2026-08-19 10:00:00');
INSERT INTO patients (patient_id, mrn, full_name, date_of_birth, preferred_language, gender, email, created_at) VALUES (20, 'MRN-FAKE-0020', 'Naina Sethi', '1993-05-25', 'Hindi', 'female', 'naina.fake@example.test', '2026-08-20 10:00:00');
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (1, 1, '9000000001', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (2, 1, '9000000002', 'other', 0);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (3, 2, '9000000003', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (4, 2, '9000000004', 'other', 0);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (5, 3, '9000000005', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (6, 3, '9000000006', 'other', 0);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (7, 4, '9000000007', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (8, 4, '9000000008', 'other', 0);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (9, 5, '9000000009', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (10, 6, '9000000011', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (11, 7, '9000000013', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (12, 8, '9000000015', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (13, 9, '9000000017', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (14, 10, '9000000019', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (15, 11, '9000000021', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (16, 12, '9000000023', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (17, 13, '9000000025', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (18, 14, '9000000027', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (19, 15, '9000000029', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (20, 16, '9000000031', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (21, 17, '9000000033', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (22, 18, '9000000035', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (23, 19, '9000000037', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (24, 20, '9000000039', 'self', 1);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (26, 6, '9000000009', 'other', 0);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (27, 17, '9000000034', 'caregiver', 0);
INSERT INTO patient_phones (phone_id, patient_id, phone_number, label, is_primary) VALUES (28, 18, '9000000036', 'caregiver', 0);
INSERT INTO allergies (allergy_id, patient_id, substance, reaction, severity, noted_date) VALUES (1, 1, 'penicillin', 'rash', 'moderate', '2026-08-22');
INSERT INTO allergies (allergy_id, patient_id, substance, reaction, severity, noted_date) VALUES (2, 4, 'ibuprofen', 'facial swelling', 'severe', '2026-08-22');
INSERT INTO allergies (allergy_id, patient_id, substance, reaction, severity, noted_date) VALUES (3, 7, 'dust mites', 'sneezing', 'mild', '2026-08-22');
INSERT INTO allergies (allergy_id, patient_id, substance, reaction, severity, noted_date) VALUES (4, 12, 'amoxicillin', 'hives', 'moderate', '2026-08-22');
INSERT INTO allergies (allergy_id, patient_id, substance, reaction, severity, noted_date) VALUES (5, 18, 'peanuts', 'hives', 'moderate', '2026-08-22');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (1, 1, 'hypertension', 'I10', 'active', '2020-04-11', 1, '2020-04-11');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (2, 2, 'type 2 diabetes mellitus', 'E11.9', 'active', '2021-08-19', 3, '2021-08-19');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (3, 3, 'hyperlipidemia', 'E78.5', 'active', '2019-02-07', 1, '2019-02-07');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (4, 4, 'asthma', 'J45.909', 'active', '2018-11-30', 4, '2018-11-30');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (5, 5, 'gastroesophageal reflux disease', 'K21.9', 'active', '2022-01-14', 3, '2022-01-14');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (6, 7, 'hypertension', 'I10', 'active', '2017-09-12', 4, '2017-09-12');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (7, 9, 'type 2 diabetes mellitus', 'E11.9', 'active', '2020-06-20', 1, '2020-06-20');
INSERT INTO conditions (condition_id, patient_id, name, icd10_code, status, onset_date, noted_by, noted_date) VALUES (8, 10, 'hypothyroidism', 'E03.9', 'active', '2023-03-04', 3, '2023-03-04');
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (1, 1, 'amlodipine', '5 mg', 'once daily', 'oral', 1, '2026-08-25', NULL, 2, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (2, 1, 'atorvastatin', '20 mg', 'once nightly', 'oral', 1, '2026-08-25', NULL, 2, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (3, 2, 'metformin', '500 mg', 'twice daily', 'oral', 3, '2026-08-24', NULL, 3, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (4, 2, 'lisinopril', '10 mg', 'once daily', 'oral', 3, '2026-08-24', NULL, 3, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (5, 3, 'atorvastatin', '20 mg', 'once nightly', 'oral', 1, '2026-08-23', NULL, 2, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (6, 4, 'omeprazole', '20 mg', 'once daily', 'oral', 4, '2026-08-22', NULL, 1, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (7, 5, 'omeprazole', '20 mg', 'once daily', 'oral', 3, '2026-08-21', NULL, 2, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (8, 7, 'metoprolol', '25 mg', 'twice daily', 'oral', 4, '2026-08-20', NULL, 2, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (9, 7, 'lisinopril', '10 mg', 'once daily', 'oral', 4, '2026-08-20', NULL, 2, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (10, 9, 'metformin', '500 mg', 'twice daily', 'oral', 3, '2026-08-19', NULL, 2, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (11, 10, 'paracetamol', '500 mg', 'as needed', 'oral', 4, '2026-08-18', NULL, 0, NULL, 'active', 0, NULL);
INSERT INTO prescriptions (prescription_id, patient_id, drug_name, dose, frequency, route, prescribing_doctor_id, start_date, end_date, refills_remaining, last_filled_date, status, refill_requested, refill_requested_at) VALUES (12, 2, 'amoxicillin', '500 mg', 'three times daily', 'oral', 3, '2026-08-10', NULL, 0, NULL, 'discontinued', 0, NULL);
INSERT INTO insurance_providers (provider_id, name, phone, claims_address) VALUES (1, 'Fictional Health Cooperative', '9000001001', NULL);
INSERT INTO insurance_providers (provider_id, name, phone, claims_address) VALUES (2, 'DemoCare Insurance', '9000001002', NULL);
INSERT INTO insurance_providers (provider_id, name, phone, claims_address) VALUES (3, 'ExampleShield Health', '9000001003', NULL);
INSERT INTO insurance_providers (provider_id, name, phone, claims_address) VALUES (4, 'Prototype Medical Cover', '9000001004', NULL);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (1, 1, 1, 'DEMO-HC-0001', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (2, 2, 2, 'DEMO-DC-0002', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (3, 3, 3, 'DEMO-ES-0003', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (4, 4, 4, 'DEMO-PM-0004', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (5, 5, 1, 'DEMO-HC-0005', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (6, 6, 2, 'DEMO-DC-0006', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (7, 7, 3, 'DEMO-ES-0007', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (8, 8, 4, 'DEMO-PM-0008', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (9, 9, 1, 'DEMO-HC-0009', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (10, 10, 2, 'DEMO-DC-0010', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (11, 11, 3, 'DEMO-ES-0011', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (12, 12, 4, 'DEMO-PM-0012', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (13, 13, 1, 'DEMO-HC-0013', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (14, 14, 2, 'DEMO-DC-0014', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO patient_insurance (patient_insurance_id, patient_id, provider_id, member_id, group_number, plan_name, coverage_start, coverage_end, is_primary) VALUES (15, 15, 3, 'DEMO-ES-0015', NULL, NULL, '2026-01-01', '2026-12-31', 1);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('GLUCOSE', 'Blood Glucose', 'mg/dL', 'mg/dL', 70, 99, 6);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('CBC', 'Complete Blood Count', 'blood', 'cells/uL', 4000000, 11000000, 24);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('LIPID', 'Lipid Profile', 'blood', 'mg/dL', 0, 200, 24);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('TSH', 'Thyroid Function Test', 'blood', 'mIU/L', 0.4, 4, 24);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('CXR', 'Chest X-Ray', 'image', 'study', 0, 1, 12);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('HBA1C', 'HbA1c', 'blood', '%', 4, 5.6, 24);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('BMP', 'Basic Metabolic Panel', 'blood', 'mmol/L', 0, 0, 24);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('ECG', 'Electrocardiogram', 'electrical tracing', 'bpm', 60, 100, 2);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('KNEE_XR', 'Knee X-Ray', 'image', 'study', 0, 1, 12);
INSERT INTO test_catalog (test_code, name, specimen, unit, normal_low, normal_high, turnaround_hours) VALUES ('VIT_D', 'Vitamin D', 'blood', 'ng/mL', 30, 100, 24);
INSERT INTO condition_test_map (map_id, condition_name, test_code) VALUES (1, 'type 2 diabetes mellitus', 'GLUCOSE');
INSERT INTO condition_test_map (map_id, condition_name, test_code) VALUES (2, 'type 2 diabetes mellitus', 'HBA1C');
INSERT INTO condition_test_map (map_id, condition_name, test_code) VALUES (3, 'hypertension', 'BMP');
INSERT INTO condition_test_map (map_id, condition_name, test_code) VALUES (4, 'hypertension', 'ECG');
INSERT INTO condition_test_map (map_id, condition_name, test_code) VALUES (5, 'hyperlipidemia', 'LIPID');
INSERT INTO condition_test_map (map_id, condition_name, test_code) VALUES (6, 'hypothyroidism', 'TSH');
INSERT INTO condition_test_map (map_id, condition_name, test_code) VALUES (7, 'asthma', 'CXR');
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (1, 1, 1, '2026-09-01', '09:00', 'completed', 'Hypertension follow-up', 'walk_in', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (2, 2, 3, '2026-09-01', '10:00', 'completed', 'Diabetes review', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (3, 3, 1, '2026-09-02', '14:00', 'completed', 'Lipid review', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (4, 4, 4, '2026-09-03', '09:00', 'cancelled', 'Asthma check', 'voice', '2026-08-28 10:00:00', '2026-08-28 10:00:00', NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (5, 5, 3, '2026-09-03', '14:00', 'no-show', 'Reflux symptoms', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (6, 7, 4, '2026-09-04', '10:00', 'completed', 'Blood pressure check', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (7, 9, 3, '2026-09-07', '09:00', 'completed', 'Diabetes follow-up', 'walk_in', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (8, 10, 4, '2026-09-08', '15:00', 'completed', 'Thyroid review', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (9, 11, 1, '2026-09-08', '10:00', 'cancelled', 'Palpitations', 'voice', '2026-08-28 10:00:00', '2026-08-28 10:00:00', NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (10, 12, 5, '2026-09-09', '09:00', 'no-show', 'Childhood allergy review', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (11, 13, 1, '2026-09-11', '10:00', 'booked', 'Routine cardiac consultation', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (12, 14, 2, '2026-09-11', '14:00', 'booked', 'Knee pain', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (13, 15, 3, '2026-09-10', '14:00', 'booked', 'General health review', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (14, 17, 5, '2026-09-14', '10:00', 'booked', 'Paediatric follow-up', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO appointments (appointment_id, patient_id, doctor_id, appt_date, appt_time, status, reason, booked_via, booked_at, cancelled_at, call_id) VALUES (15, 18, 6, '2026-09-14', '15:00', 'booked', 'Wrist pain', 'voice', '2026-08-28 10:00:00', NULL, NULL);
INSERT INTO intake_forms (intake_id, patient_id, appointment_id, call_id, reason_for_visit, pain_level, allergies_reported, current_medications, insurance_id_provided, raw_answers_json, submitted_at) VALUES (1, 1, 1, NULL, 'Hypertension follow-up', 1, 'No known medication allergies', 'amlodipine 5 mg daily; atorvastatin 20 mg nightly', 'DEMO-HC-0001', NULL, '2026-09-01 08:45:00');
INSERT INTO intake_forms (intake_id, patient_id, appointment_id, call_id, reason_for_visit, pain_level, allergies_reported, current_medications, insurance_id_provided, raw_answers_json, submitted_at) VALUES (2, 2, 2, NULL, 'Diabetes review', 1, 'None reported', 'metformin 500 mg twice daily; lisinopril 10 mg daily', 'DEMO-DC-0002', NULL, '2026-09-01 09:40:00');
INSERT INTO intake_forms (intake_id, patient_id, appointment_id, call_id, reason_for_visit, pain_level, allergies_reported, current_medications, insurance_id_provided, raw_answers_json, submitted_at) VALUES (3, 3, 3, NULL, 'Lipid review', 0, 'None reported', 'atorvastatin 20 mg nightly', 'DEMO-ES-0003', NULL, '2026-09-02 13:40:00');
INSERT INTO intake_forms (intake_id, patient_id, appointment_id, call_id, reason_for_visit, pain_level, allergies_reported, current_medications, insurance_id_provided, raw_answers_json, submitted_at) VALUES (4, 6, 7, NULL, 'Blood pressure check', 2, 'Dust mite allergy', 'metoprolol 25 mg twice daily; lisinopril 10 mg daily', 'DEMO-ES-0007', NULL, '2026-09-04 09:40:00');
INSERT INTO intake_forms (intake_id, patient_id, appointment_id, call_id, reason_for_visit, pain_level, allergies_reported, current_medications, insurance_id_provided, raw_answers_json, submitted_at) VALUES (5, 7, 9, NULL, 'Diabetes follow-up', 0, 'None reported', 'metformin 500 mg twice daily', 'DEMO-HC-0009', NULL, '2026-09-07 08:40:00');
INSERT INTO intake_forms (intake_id, patient_id, appointment_id, call_id, reason_for_visit, pain_level, allergies_reported, current_medications, insurance_id_provided, raw_answers_json, submitted_at) VALUES (6, 8, 10, NULL, 'Thyroid review', 1, 'None reported', 'paracetamol as needed', 'DEMO-DC-0010', NULL, '2026-09-08 14:30:00');
INSERT INTO test_orders (order_id, patient_id, test_code, ordering_doctor_id, ordered_date, collected_date, resulted_date, result_value, result_text, abnormal_flag, is_critical, doctor_reviewed, reviewed_by_doctor_id, reviewed_date, status) VALUES (1, 2, 'GLUCOSE', 3, '2026-09-01 11:00:00', '2026-09-01 11:30:00', '2026-09-01 16:00:00', 118, 'Fasting blood glucose', 'high', 0, 1, 3, '2026-09-01 16:00:00', 'reviewed');
INSERT INTO test_orders (order_id, patient_id, test_code, ordering_doctor_id, ordered_date, collected_date, resulted_date, result_value, result_text, abnormal_flag, is_critical, doctor_reviewed, reviewed_by_doctor_id, reviewed_date, status) VALUES (2, 2, 'HBA1C', 3, '2026-09-01 11:00:00', '2026-09-01 11:30:00', '2026-09-02 10:00:00', 6.8, 'HbA1c', 'high', 0, 1, 3, '2026-09-02 10:00:00', 'reviewed');
INSERT INTO test_orders (order_id, patient_id, test_code, ordering_doctor_id, ordered_date, collected_date, resulted_date, result_value, result_text, abnormal_flag, is_critical, doctor_reviewed, reviewed_by_doctor_id, reviewed_date, status) VALUES (3, 3, 'LIPID', 1, '2026-09-02 15:30:00', '2026-09-02 16:00:00', '2026-09-03 09:00:00', 212, 'Total cholesterol', 'high', 0, 1, 1, '2026-09-03 09:00:00', 'reviewed');
INSERT INTO test_orders (order_id, patient_id, test_code, ordering_doctor_id, ordered_date, collected_date, resulted_date, result_value, result_text, abnormal_flag, is_critical, doctor_reviewed, reviewed_by_doctor_id, reviewed_date, status) VALUES (4, 10, 'TSH', 4, '2026-09-08 16:00:00', '2026-09-08 16:15:00', '2026-09-09 10:00:00', 3.2, 'TSH', 'high', 0, 1, 4, '2026-09-09 10:00:00', 'reviewed');
INSERT INTO test_orders (order_id, patient_id, test_code, ordering_doctor_id, ordered_date, collected_date, resulted_date, result_value, result_text, abnormal_flag, is_critical, doctor_reviewed, reviewed_by_doctor_id, reviewed_date, status) VALUES (5, 7, 'ECG', 4, '2026-09-04 11:00:00', '2026-09-04 11:15:00', '2026-09-04 13:00:00', 72, 'Normal sinus rhythm', 'normal', 0, 1, 4, '2026-09-04 13:00:00', 'reviewed');
INSERT INTO test_orders (order_id, patient_id, test_code, ordering_doctor_id, ordered_date, collected_date, resulted_date, result_value, result_text, abnormal_flag, is_critical, doctor_reviewed, reviewed_by_doctor_id, reviewed_date, status) VALUES (6, 1, 'LIPID', 1, '2026-09-01 11:00:00', '2026-09-01 11:20:00', '2026-09-02 09:00:00', 188, 'Total cholesterol', 'normal', 0, 1, 1, '2026-09-02 09:00:00', 'reviewed');
INSERT INTO bills (bill_id, patient_id, appointment_id, bill_date, due_date, total_amount, status) VALUES (1, 1, 1, '2026-09-01', '2026-09-15', 1550, 'paid');
INSERT INTO bills (bill_id, patient_id, appointment_id, bill_date, due_date, total_amount, status) VALUES (2, 2, 2, '2026-09-01', '2026-09-15', 1280, 'partially-paid');
INSERT INTO bills (bill_id, patient_id, appointment_id, bill_date, due_date, total_amount, status) VALUES (3, 3, 3, '2026-09-02', '2026-09-16', 1550, 'open');
INSERT INTO bills (bill_id, patient_id, appointment_id, bill_date, due_date, total_amount, status) VALUES (4, 7, 6, '2026-09-04', '2026-09-18', 1100, 'paid');
INSERT INTO bills (bill_id, patient_id, appointment_id, bill_date, due_date, total_amount, status) VALUES (5, 9, 7, '2026-09-07', '2026-09-21', 1100, 'partially-paid');
INSERT INTO bills (bill_id, patient_id, appointment_id, bill_date, due_date, total_amount, status) VALUES (6, 10, 8, '2026-09-08', '2026-09-22', 1200, 'paid');
INSERT INTO bills (bill_id, patient_id, appointment_id, bill_date, due_date, total_amount, status) VALUES (7, 11, 9, '2026-09-08', '2026-09-23', 900, 'open');
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (1, 1, 'Cardiology consultation', '99213', 1, 900, 900);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (2, 1, 'Lipid Profile', '80050', 1, 650, 650);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (3, 2, 'General Medicine consultation', '99213', 1, 600, 600);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (4, 2, 'Blood Glucose', '80050', 1, 180, 180);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (5, 2, 'HbA1c', '80050', 1, 500, 500);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (6, 3, 'Cardiology consultation', '99213', 1, 900, 900);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (7, 3, 'Lipid Profile', '80050', 1, 650, 650);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (8, 4, 'General Medicine consultation', '99213', 1, 600, 600);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (9, 4, 'Basic Metabolic Panel', '80050', 1, 500, 500);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (10, 5, 'General Medicine consultation', '99213', 1, 600, 600);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (11, 5, 'Blood Glucose', '80050', 1, 180, 180);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (12, 5, 'HbA1c', '80050', 1, 320, 320);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (13, 6, 'Internal Medicine consultation', '99213', 1, 650, 650);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (14, 6, 'Thyroid Function Test', '80050', 1, 550, 550);
INSERT INTO bill_items (item_id, bill_id, description, cpt_code, quantity, unit_price, amount) VALUES (15, 7, 'Cardiology consultation', '99213', 1, 900, 900);
INSERT INTO payments (payment_id, bill_id, amount, method, paid_date, reference) VALUES (1, 1, 310, 'online', '2026-09-01 17:00:00', 'DEMO-PAY-0001');
INSERT INTO payments (payment_id, bill_id, amount, method, paid_date, reference) VALUES (2, 2, 200, 'card', '2026-09-01 17:30:00', 'DEMO-PAY-0002');
INSERT INTO payments (payment_id, bill_id, amount, method, paid_date, reference) VALUES (3, 4, 330, 'online', '2026-09-04 17:00:00', 'DEMO-PAY-0003');
INSERT INTO payments (payment_id, bill_id, amount, method, paid_date, reference) VALUES (4, 5, 130, 'cash', '2026-09-07 18:00:00', 'DEMO-PAY-0004');
INSERT INTO payments (payment_id, bill_id, amount, method, paid_date, reference) VALUES (5, 6, 300, 'card', '2026-09-08 17:30:00', 'DEMO-PAY-0005');
INSERT INTO wards (ward_id, name, department_id, floor) VALUES (1, 'Demo ICU North', 1, '6');
INSERT INTO wards (ward_id, name, department_id, floor) VALUES (2, 'Demo ICU South', 1, '6');
INSERT INTO wards (ward_id, name, department_id, floor) VALUES (3, 'Demo General Ward', 3, '4');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (1, 1, 'N-01', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (2, 1, 'N-02', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (3, 1, 'N-03', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (4, 1, 'N-04', 'cleaning');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (5, 1, 'N-05', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (6, 1, 'N-06', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (7, 2, 'S-01', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (8, 2, 'S-02', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (9, 2, 'S-03', 'cleaning');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (10, 2, 'S-04', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (11, 2, 'S-05', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (12, 2, 'S-06', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (13, 3, 'G-01', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (14, 3, 'G-02', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (15, 3, 'G-03', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (16, 3, 'G-04', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (17, 3, 'G-05', 'cleaning');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (18, 3, 'G-06', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (19, 3, 'G-07', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (20, 3, 'G-08', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (21, 3, 'G-09', 'occupied');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (22, 3, 'G-10', 'vacant');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (23, 3, 'G-11', 'cleaning');
INSERT INTO beds (bed_id, ward_id, bed_label, status) VALUES (24, 3, 'G-12', 'vacant');

-- ── default doctor schedules (Mon-Fri x 6 times per active doctor) ──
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

