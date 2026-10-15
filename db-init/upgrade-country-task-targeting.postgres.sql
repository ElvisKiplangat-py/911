-- Country selection and task eligibility for existing PostgreSQL databases.
-- Apply once before deploying the matching application version.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS country_code VARCHAR(2);
CREATE INDEX IF NOT EXISTS ix_users_country_code ON users (country_code);

ALTER TABLE task_offers
    ADD COLUMN IF NOT EXISTS target_country VARCHAR(3) NOT NULL DEFAULT 'ALL';
CREATE INDEX IF NOT EXISTS ix_task_offers_target_country ON task_offers (target_country);
