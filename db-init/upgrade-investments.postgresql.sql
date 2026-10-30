-- Store member investment principals, selected lock periods, and maturity values.
-- Apply this migration to PostgreSQL before deploying the Investments feature.

CREATE TABLE IF NOT EXISTS investments (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    package_key VARCHAR(40) NOT NULL,
    package_name VARCHAR(100) NOT NULL,
    principal_amount INTEGER NOT NULL,
    term_key VARCHAR(20) NOT NULL,
    term_days INTEGER NOT NULL,
    return_rate_bps INTEGER NOT NULL,
    maturity_amount INTEGER NOT NULL,
    invested_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    matures_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'locked',
    withdrawn_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_investments_principal_positive CHECK (principal_amount > 0),
    CONSTRAINT ck_investments_term_positive CHECK (term_days > 0),
    CONSTRAINT ck_investments_return_nonnegative CHECK (return_rate_bps >= 0),
    CONSTRAINT ck_investments_maturity_amount CHECK (maturity_amount >= principal_amount),
    CONSTRAINT ck_investments_status CHECK (status IN ('locked', 'paid'))
);

CREATE INDEX IF NOT EXISTS ix_investments_user_id ON investments (user_id);
CREATE INDEX IF NOT EXISTS ix_investments_status ON investments (status);
CREATE INDEX IF NOT EXISTS idx_investments_user_status_maturity
    ON investments (user_id, status, matures_at);
