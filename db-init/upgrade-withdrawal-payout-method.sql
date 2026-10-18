-- Run once against an existing MySQL/MariaDB database before deploying country-specific withdrawal destinations.
-- If withdrawal_requests does not exist yet, run upgrade-withdrawal-requests.sql first.
ALTER TABLE withdrawal_requests
    ADD COLUMN payout_method VARCHAR(16) NOT NULL DEFAULT 'mpesa' AFTER phone,
    ADD COLUMN payout_details VARCHAR(254) NOT NULL DEFAULT '' AFTER payout_method,
    ADD COLUMN payout_amount DECIMAL(12, 2) NOT NULL DEFAULT 0 AFTER payout_details,
    ADD COLUMN payout_currency VARCHAR(3) NOT NULL DEFAULT 'KES' AFTER payout_amount,
    ADD COLUMN exchange_rate DECIMAL(12, 4) NULL AFTER payout_currency;

-- Existing requests were M-PESA requests with KES wallet and payout amounts.
UPDATE withdrawal_requests
SET payout_details = phone,
    payout_amount = amount
WHERE payout_details = '' OR payout_amount = 0;
