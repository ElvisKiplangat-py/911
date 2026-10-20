-- Apply to the Railway PostgreSQL database before deploying code that adds
-- self-service account closure.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP WITHOUT TIME ZONE;
