-- PostgreSQL schema for task passes, published tasks, and member submissions.
-- Run before upgrade-task-package-participation.postgresql.sql,
-- upgrade-whatsapp-earning-tasks.postgresql.sql, and
-- upgrade-task-pass-daily-rewards.postgresql.sql.

CREATE TABLE IF NOT EXISTS package_purchases (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    package_key VARCHAR(40) NOT NULL,
    package_name VARCHAR(100) NOT NULL,
    amount INTEGER NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_package_purchase_user_package UNIQUE (user_id, package_key)
);

CREATE TABLE IF NOT EXISTS task_offers (
    id SERIAL PRIMARY KEY,
    title VARCHAR(120) NOT NULL,
    task_type VARCHAR(24) NOT NULL DEFAULT 'sponsored_visit',
    description TEXT NOT NULL,
    instructions TEXT NOT NULL,
    destination_url VARCHAR(500),
    promo_image_url VARCHAR(500),
    package_key VARCHAR(40) NOT NULL DEFAULT 'whatsapp-earn',
    target_country VARCHAR(3) NOT NULL DEFAULT 'ALL',
    audience VARCHAR(20) NOT NULL DEFAULT 'all_members',
    reward_amount INTEGER NOT NULL,
    budget_amount INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS task_submissions (
    id SERIAL PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES task_offers(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    proof TEXT NOT NULL,
    proof_url VARCHAR(500),
    claimed_view_count INTEGER,
    verified_view_count INTEGER,
    reward_amount INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    review_note VARCHAR(500),
    reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    submitted_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMP WITHOUT TIME ZONE,
    reward_credited_at TIMESTAMP WITHOUT TIME ZONE,
    CONSTRAINT uq_task_submission_user_task UNIQUE (task_id, user_id)
);

-- Bring earlier versions of these tables up to the fields used by the app.
ALTER TABLE task_offers
    ADD COLUMN IF NOT EXISTS task_type VARCHAR(24) NOT NULL DEFAULT 'sponsored_visit',
    ADD COLUMN IF NOT EXISTS promo_image_url VARCHAR(500),
    ADD COLUMN IF NOT EXISTS package_key VARCHAR(40) NOT NULL DEFAULT 'whatsapp-earn',
    ADD COLUMN IF NOT EXISTS target_country VARCHAR(3) NOT NULL DEFAULT 'ALL',
    ADD COLUMN IF NOT EXISTS audience VARCHAR(20) NOT NULL DEFAULT 'all_members';

ALTER TABLE task_submissions
    ADD COLUMN IF NOT EXISTS proof_url VARCHAR(500),
    ADD COLUMN IF NOT EXISTS claimed_view_count INTEGER,
    ADD COLUMN IF NOT EXISTS verified_view_count INTEGER,
    ADD COLUMN IF NOT EXISTS reward_amount INTEGER;

UPDATE task_submissions AS submissions
SET reward_amount = COALESCE(offers.reward_amount, 0)
FROM task_offers AS offers
WHERE offers.id = submissions.task_id
  AND submissions.reward_amount IS NULL;

ALTER TABLE task_submissions
    ALTER COLUMN reward_amount SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_package_purchase_user_package
    ON package_purchases (user_id, package_key);
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_submission_user_task
    ON task_submissions (task_id, user_id);
CREATE INDEX IF NOT EXISTS idx_package_purchases_user_created_at
    ON package_purchases (user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_task_offers_status_created_at
    ON task_offers (status, created_at);
CREATE INDEX IF NOT EXISTS ix_task_offers_target_country
    ON task_offers (target_country);
CREATE INDEX IF NOT EXISTS idx_task_submissions_task_status
    ON task_submissions (task_id, status);
CREATE INDEX IF NOT EXISTS idx_task_submissions_user_id
    ON task_submissions (user_id);
CREATE INDEX IF NOT EXISTS idx_task_submissions_status_submitted_at
    ON task_submissions (status, submitted_at);
