-- Apply once to an existing PostgreSQL database before deploying country-specific withdrawal destinations.
-- If withdrawal_requests does not exist yet, create it using the PostgreSQL equivalent of
-- db-init/upgrade-withdrawal-requests.sql first.
ALTER TABLE withdrawal_requests
    ADD COLUMN IF NOT EXISTS payout_method VARCHAR(16) NOT NULL DEFAULT 'mpesa',
    ADD COLUMN IF NOT EXISTS payout_details VARCHAR(254) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS payout_amount NUMERIC(12, 2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS payout_currency VARCHAR(3) NOT NULL DEFAULT 'KES',
    ADD COLUMN IF NOT EXISTS exchange_rate NUMERIC(12, 4);

-- Existing requests were M-PESA requests with KES wallet and payout amounts.
UPDATE withdrawal_requests
SET payout_details = phone,
    payout_amount = amount
WHERE payout_details = '' OR payout_amount = 0;
