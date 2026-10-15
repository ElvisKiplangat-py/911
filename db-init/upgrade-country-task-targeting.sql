-- Country selection and task eligibility for existing MySQL databases.
-- Apply once before deploying the matching application version.
ALTER TABLE users
    ADD COLUMN country_code VARCHAR(2) NULL,
    ADD INDEX ix_users_country_code (country_code);

ALTER TABLE task_offers
    ADD COLUMN target_country VARCHAR(3) NOT NULL DEFAULT 'ALL',
    ADD INDEX ix_task_offers_target_country (target_country);
