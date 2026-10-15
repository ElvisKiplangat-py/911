-- PayPal checkout support for existing MySQL databases.
-- Apply once before deploying the PayPal-enabled application.
ALTER TABLE payments
    ADD COLUMN payment_method VARCHAR(16) NOT NULL DEFAULT 'mpesa' AFTER payment_type,
    ADD COLUMN provider_reference VARCHAR(80) NULL,
    ADD COLUMN provider_amount DECIMAL(12, 2) NULL,
    ADD COLUMN provider_currency VARCHAR(3) NULL,
    ADD COLUMN exchange_rate DECIMAL(12, 4) NULL,
    ADD INDEX ix_payments_payment_method (payment_method),
    ADD UNIQUE INDEX ix_payments_provider_reference (provider_reference);
