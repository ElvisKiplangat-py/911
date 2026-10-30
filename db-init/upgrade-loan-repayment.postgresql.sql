-- Add repayment terms and repayment tracking for newly submitted loan requests.
-- Existing loan requests remain unchanged and receive no retroactive due date.
ALTER TABLE loan_requests
    ADD COLUMN IF NOT EXISTS loan_term_months INTEGER,
    ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMP WITHOUT TIME ZONE,
    ADD COLUMN IF NOT EXISTS repayment_due_at TIMESTAMP WITHOUT TIME ZONE,
    ADD COLUMN IF NOT EXISTS repaid_at TIMESTAMP WITHOUT TIME ZONE,
    ADD COLUMN IF NOT EXISTS repayment_note VARCHAR(500);

CREATE INDEX IF NOT EXISTS idx_loan_requests_repayment_due
    ON loan_requests (status, repayment_due_at, repaid_at);
