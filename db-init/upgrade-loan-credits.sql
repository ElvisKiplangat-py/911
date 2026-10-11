-- Run once against an existing database after loan_requests has been created.
-- Approved historical requests remain uncredited until an admin explicitly issues the credit.
ALTER TABLE loan_requests ADD COLUMN credit_awarded_at DATETIME NULL;
