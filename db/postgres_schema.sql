-- SevaFix Home Appliance Care — PostgreSQL Schema
-- Enforces double-booking prevention at the database constraint level.

CREATE TABLE IF NOT EXISTS customers (
    customer_id         TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    phone               TEXT NOT NULL UNIQUE,
    preferred_language  TEXT NOT NULL DEFAULT 'en',
    address             TEXT NOT NULL,
    landmark            TEXT NOT NULL,
    do_not_call         BOOLEAN NOT NULL DEFAULT FALSE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS technicians (
    technician_id       TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    phone               TEXT NOT NULL UNIQUE,
    specialties_json    TEXT NOT NULL,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id            TEXT PRIMARY KEY,
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    technician_id       TEXT REFERENCES technicians(technician_id),
    visit_date          DATE NOT NULL,
    slot_code           TEXT NOT NULL CHECK (
                            slot_code IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')
                        ),
    appliance_type      TEXT NOT NULL,
    reported_issue      TEXT NOT NULL,
    landmark            TEXT,
    status              TEXT NOT NULL DEFAULT 'booked',
    is_urgent           BOOLEAN NOT NULL DEFAULT FALSE,
    notes               TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS waiting_list (
    waitlist_id         TEXT PRIMARY KEY,
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    appliance_type      TEXT NOT NULL,
    reported_issue      TEXT NOT NULL,
    preferred_slot      TEXT NOT NULL CHECK (
                            preferred_slot IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')
                        ),
    priority            INTEGER NOT NULL,
    status              TEXT NOT NULL DEFAULT 'waiting' CHECK (
                            status IN ('waiting', 'assigned', 'expired', 'cancelled')
                        ),
    assigned_visit_id   TEXT REFERENCES visits(visit_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS call_responses (
    response_id         BIGSERIAL PRIMARY KEY,
    visit_id            TEXT NOT NULL REFERENCES visits(visit_id),
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    attempt_number      INTEGER NOT NULL DEFAULT 1,
    call_status         TEXT NOT NULL CHECK (
                            call_status IN (
                                'confirmed',
                                'cancelled',
                                'reschedule_requested',
                                'wrong_key',
                                'no_answer',
                                'dnd_opt_out'
                            )
                        ),
    dtmf_key            TEXT,
    raw_response_summary TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS final_schedule (
    schedule_id         BIGSERIAL PRIMARY KEY,
    visit_id            TEXT NOT NULL REFERENCES visits(visit_id),
    technician_id       TEXT NOT NULL REFERENCES technicians(technician_id),
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    visit_date          DATE NOT NULL,
    slot_code           TEXT NOT NULL CHECK (
                            slot_code IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')
                        ),
    source_type         TEXT NOT NULL CHECK (
                            source_type IN ('tentative_booked', 'confirmed', 'rescheduled', 'waitlist')
                        ),
    status              TEXT NOT NULL CHECK (
                            status IN (
                                'tentative_booked',
                                'confirmed',
                                'rescheduled',
                                'waitlist_assigned',
                                'held_pending_human',
                                'urgent_safety_dispatch'
                            )
                        ),
    decision_reason     TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Prevents the same technician slot from EVER being booked twice on the same date:
    CONSTRAINT uq_final_schedule_tech_slot UNIQUE (technician_id, visit_date, slot_code),
    CONSTRAINT uq_final_schedule_visit UNIQUE (visit_id)
);

CREATE INDEX IF NOT EXISTS idx_visits_date_status ON visits(visit_date, status);
CREATE INDEX IF NOT EXISTS idx_call_responses_visit ON call_responses(visit_id);
CREATE INDEX IF NOT EXISTS idx_final_schedule_date_tech ON final_schedule(visit_date, technician_id, slot_code);
