-- 1. Required Demo Query: Tomorrow's Schedule Listed by Technician
SELECT
    t.technician_id,
    t.name AS technician_name,
    fs.slot_code,
    fs.visit_id,
    c.name AS customer_name,
    c.phone,
    v.appliance_type,
    v.reported_issue,
    COALESCE(v.landmark, c.landmark) AS landmark,
    fs.source_type,
    fs.status,
    fs.decision_reason
FROM final_schedule fs
JOIN technicians t ON t.technician_id = fs.technician_id
JOIN customers c ON c.customer_id = fs.customer_id
JOIN visits v ON v.visit_id = fs.visit_id
WHERE fs.visit_date = CURRENT_DATE + INTERVAL '1 day'
ORDER BY t.technician_id ASC, fs.slot_code ASC;


-- 2. All Call Responses (including no_answer, wrong_key, dnd_opt_out)
SELECT
    cr.response_id,
    cr.visit_id,
    c.name AS customer_name,
    cr.call_status,
    cr.dtmf_key,
    cr.raw_response_summary,
    c.do_not_call,
    cr.created_at
FROM call_responses cr
JOIN customers c ON c.customer_id = cr.customer_id
ORDER BY cr.response_id ASC;


-- 3. Waiting List Backfill Audit
SELECT
    w.waitlist_id,
    c.name AS customer_name,
    w.appliance_type,
    w.preferred_slot,
    w.status,
    w.assigned_visit_id,
    fs.technician_id,
    fs.slot_code AS assigned_slot
FROM waiting_list w
JOIN customers c ON c.customer_id = w.customer_id
LEFT JOIN final_schedule fs ON fs.visit_id = w.assigned_visit_id
ORDER BY w.priority ASC;


-- 4. Double-Booking Prevention Verification (Expected to FAIL with unique constraint violation)
-- Assuming T1 already holds ('T1', tomorrow, '09:00-11:00'):
-- INSERT INTO final_schedule (visit_id, technician_id, customer_id, visit_date, slot_code, source_type, status, decision_reason)
-- VALUES ('V99', 'T1', 'C11', CURRENT_DATE + INTERVAL '1 day', '09:00-11:00', 'waitlist', 'waitlist_assigned', 'Test double-booking');
-- ERROR: duplicate key value violates unique constraint "uq_final_schedule_tech_slot"
