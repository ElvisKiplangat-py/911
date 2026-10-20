-- Apply to the Railway PostgreSQL database before deploying code that supports
-- admin-approved agent program fee waivers.
ALTER TABLE agent_applications
    ADD COLUMN IF NOT EXISTS fee_waived_at TIMESTAMP WITHOUT TIME ZONE NULL,
    ADD COLUMN IF NOT EXISTS fee_waived_by INTEGER NULL
        REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS fee_waiver_note VARCHAR(500) NULL;
