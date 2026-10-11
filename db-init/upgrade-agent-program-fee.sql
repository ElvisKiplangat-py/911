-- Run once against an existing MySQL/MariaDB database before deploying the paid agent program.
-- If agent_applications does not exist yet, run upgrade-agent-applications.sql first.
ALTER TABLE payments
    ADD COLUMN payment_type VARCHAR(32) NOT NULL DEFAULT 'wallet_deposit' AFTER amount,
    ADD INDEX idx_payments_payment_type (payment_type);

ALTER TABLE agent_applications
    ADD COLUMN fee_payment_id INT NULL AFTER status,
    ADD COLUMN fee_paid_at DATETIME NULL AFTER fee_payment_id,
    ADD CONSTRAINT fk_agent_applications_fee_payment
        FOREIGN KEY (fee_payment_id) REFERENCES payments(id) ON DELETE SET NULL;

-- Applications already awaiting review when the fee is introduced remain grandfathered.
UPDATE agent_applications
SET fee_paid_at = created_at
WHERE status = 'pending' AND fee_paid_at IS NULL;
