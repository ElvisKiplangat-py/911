-- Apply once to an existing MySQL/MariaDB database after loan_requests exists.
-- Existing loan requests remain unchanged and receive no retroactive due date.
ALTER TABLE loan_requests
    ADD COLUMN loan_term_months INT NULL,
    ADD COLUMN terms_accepted_at DATETIME NULL,
    ADD COLUMN repayment_due_at DATETIME NULL,
    ADD COLUMN repaid_at DATETIME NULL,
    ADD COLUMN repayment_note VARCHAR(500) NULL;

CREATE INDEX idx_loan_requests_repayment_due
    ON loan_requests (status, repayment_due_at, repaid_at);
