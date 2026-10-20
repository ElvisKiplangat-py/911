-- Apply to Railway PostgreSQL before deploying the daily task-pass voucher code.
-- The unique constraints enforce one redemption per member per EAT calendar day.
CREATE TABLE IF NOT EXISTS daily_voucher_redemptions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    redeemed_on DATE NOT NULL,
    package_purchase_id INTEGER NOT NULL UNIQUE
        REFERENCES package_purchases(id) ON DELETE CASCADE,
    discount_amount INTEGER NOT NULL CHECK (discount_amount > 0),
    qualifying_deposit_amount INTEGER NOT NULL CHECK (qualifying_deposit_amount >= 1000),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_daily_voucher_user_day UNIQUE (user_id, redeemed_on)
);

CREATE INDEX IF NOT EXISTS idx_daily_voucher_redemptions_day
    ON daily_voucher_redemptions (redeemed_on);
