-- Apply to the Railway PostgreSQL database before deploying code that stores
-- the required phone number for newly created member accounts.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS phone_number VARCHAR(20);
