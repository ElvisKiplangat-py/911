CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    phone_number VARCHAR(20),
    country_code VARCHAR(2),
    selected_task_package_key VARCHAR(40),
    reset_token VARCHAR(255),
    INDEX idx_users_full_name (full_name),
    INDEX ix_users_country_code (country_code),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS active_sessions (
    session_key CHAR(64) PRIMARY KEY,
    user_id INT NOT NULL,
    last_seen_at DATETIME NOT NULL,
    INDEX idx_active_sessions_user_seen (user_id, last_seen_at),
    INDEX idx_active_sessions_last_seen_at (last_seen_at),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_roles (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    role_name VARCHAR(32) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_user_role UNIQUE (user_id, role_name),
    INDEX idx_user_roles_user_id (user_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS admin_mfa (
    user_id INT PRIMARY KEY,
    secret_encrypted VARCHAR(512) NOT NULL,
    verified_at DATETIME,
    last_counter BIGINT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS oauth_identities (
    id INT AUTO_INCREMENT PRIMARY KEY,
    provider VARCHAR(32) NOT NULL,
    provider_user_id VARCHAR(255) NOT NULL,
    user_id INT NOT NULL,
    CONSTRAINT uq_oauth_identity_provider_user UNIQUE (provider, provider_user_id),
    INDEX idx_oauth_identities_user_id (user_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS api_keys (
    id INT AUTO_INCREMENT PRIMARY KEY,
    'key' VARCHAR(64) UNIQUE NOT NULL,
    user_id INT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_used_at DATETIME,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS analysis_history (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    filename VARCHAR(255) NOT NULL,
    result JSON NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS payments (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    phone VARCHAR(20) NOT NULL,
    amount INT NOT NULL,
    payment_type VARCHAR(32) NOT NULL DEFAULT 'wallet_deposit',
    payment_method VARCHAR(16) NOT NULL DEFAULT 'mpesa',
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    merchant_request_id VARCHAR(80),
    checkout_request_id VARCHAR(80) UNIQUE,
    response_code VARCHAR(16),
    response_description VARCHAR(255),
    result_code INT,
    result_description VARCHAR(255),
    mpesa_receipt_number VARCHAR(64),
    provider_reference VARCHAR(80) UNIQUE,
    provider_amount DECIMAL(12, 2),
    provider_currency VARCHAR(3),
    exchange_rate DECIMAL(12, 4),
    raw_request JSON,
    raw_callback JSON,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_payments_user_id (user_id),
    INDEX idx_payments_payment_type (payment_type),
    INDEX idx_payments_payment_method (payment_method),
    INDEX idx_payments_status (status),
    INDEX idx_payments_checkout_request_id (checkout_request_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS loan_requests (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    amount INT NOT NULL,
    purpose VARCHAR(40) NOT NULL,
    phone VARCHAR(20) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    admin_note VARCHAR(500),
    credit_awarded_at DATETIME,
    loan_term_months INT,
    terms_accepted_at DATETIME,
    repayment_due_at DATETIME,
    repaid_at DATETIME,
    repayment_note VARCHAR(500),
    reviewed_by INT,
    reviewed_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_loan_requests_user_id (user_id),
    INDEX idx_loan_requests_status (status),
    INDEX idx_loan_requests_status_created_at (status, created_at),
    INDEX idx_loan_requests_repayment_due (status, repayment_due_at, repaid_at),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS withdrawal_requests (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    amount INT NOT NULL,
    phone VARCHAR(20) NOT NULL,
    payout_method VARCHAR(16) NOT NULL DEFAULT 'mpesa',
    payout_details VARCHAR(254) NOT NULL DEFAULT '',
    payout_amount DECIMAL(12, 2) NOT NULL DEFAULT 0,
    payout_currency VARCHAR(3) NOT NULL DEFAULT 'KES',
    exchange_rate DECIMAL(12, 4),
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    admin_note VARCHAR(500),
    payout_reference VARCHAR(100),
    reviewed_by INT,
    reviewed_at DATETIME,
    processed_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_withdrawal_requests_user_id (user_id),
    INDEX idx_withdrawal_requests_status (status),
    INDEX idx_withdrawal_requests_status_created_at (status, created_at),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS agent_applications (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL UNIQUE,
    phone VARCHAR(20) NOT NULL,
    whatsapp_phone VARCHAR(20),
    whatsapp_contact_consent_at DATETIME,
    location VARCHAR(100) NOT NULL,
    network VARCHAR(16) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    fee_payment_id INT,
    fee_paid_at DATETIME,
    fee_waived_at DATETIME,
    fee_waived_by INT,
    fee_waiver_note VARCHAR(500),
    fee_waiver_requested_at DATETIME,
    admin_note VARCHAR(500),
    reviewed_by INT,
    reviewed_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_agent_applications_status_created_at (status, created_at),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (fee_payment_id) REFERENCES payments(id) ON DELETE SET NULL,
    FOREIGN KEY (fee_waived_by) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS agent_appeals (
    id INT AUTO_INCREMENT PRIMARY KEY,
    application_id INT NOT NULL,
    appeal_text TEXT NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    review_note VARCHAR(500),
    reviewed_by INT,
    submitted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at DATETIME,
    INDEX idx_agent_appeals_application_id (application_id),
    INDEX idx_agent_appeals_status_submitted_at (status, submitted_at),
    FOREIGN KEY (application_id) REFERENCES agent_applications(id) ON DELETE CASCADE,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS referrals (
    id INT AUTO_INCREMENT PRIMARY KEY,
    referrer_user_id INT NOT NULL,
    referred_user_id INT NOT NULL UNIQUE,
    referral_code_id INT,
    qualifying_payment_id INT UNIQUE,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    qualified_at DATETIME,
    INDEX idx_referrals_referrer_user_id (referrer_user_id),
    INDEX idx_referrals_status (status),
    FOREIGN KEY (referrer_user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (referred_user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (referral_code_id) REFERENCES api_keys(id) ON DELETE SET NULL,
    FOREIGN KEY (qualifying_payment_id) REFERENCES payments(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS referral_rewards (
    id INT AUTO_INCREMENT PRIMARY KEY,
    referral_id INT NOT NULL,
    recipient_user_id INT NOT NULL,
    recipient_role VARCHAR(16) NOT NULL,
    amount INT NOT NULL DEFAULT 1000,
    source_payment_id INT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_referral_rewards_recipient_user_id (recipient_user_id),
    INDEX idx_referral_rewards_role_created_recipient (recipient_role, created_at, recipient_user_id),
    CONSTRAINT uq_referral_reward_role UNIQUE (referral_id, recipient_role),
    FOREIGN KEY (referral_id) REFERENCES referrals(id) ON DELETE CASCADE,
    FOREIGN KEY (recipient_user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (source_payment_id) REFERENCES payments(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS agent_deposit_commissions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    referral_id INT NOT NULL,
    recipient_user_id INT NOT NULL,
    source_payment_id INT NOT NULL UNIQUE,
    deposit_amount INT NOT NULL,
    cumulative_deposit_amount INT NOT NULL,
    commission_target_amount INT NOT NULL,
    commission_amount INT NOT NULL,
    commission_rate_bps INT NOT NULL DEFAULT 8500,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_agent_commissions_recipient_created (recipient_user_id, created_at),
    INDEX idx_agent_commissions_referral_created (referral_id, created_at),
    FOREIGN KEY (referral_id) REFERENCES referrals(id) ON DELETE CASCADE,
    FOREIGN KEY (recipient_user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (source_payment_id) REFERENCES payments(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS package_purchases (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    package_key VARCHAR(40) NOT NULL,
    package_name VARCHAR(100) NOT NULL,
    amount INT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_package_purchase_user_package UNIQUE (user_id, package_key),
    INDEX idx_package_purchases_user_created_at (user_id, created_at),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS daily_voucher_redemptions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    redeemed_on DATE NOT NULL,
    package_purchase_id INT NOT NULL UNIQUE,
    discount_amount INT NOT NULL,
    qualifying_deposit_amount INT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_daily_voucher_user_day UNIQUE (user_id, redeemed_on),
    CONSTRAINT ck_daily_voucher_positive_discount CHECK (discount_amount > 0),
    CONSTRAINT ck_daily_voucher_qualifying_deposit CHECK (qualifying_deposit_amount >= 1000),
    INDEX idx_daily_voucher_redemptions_day (redeemed_on),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (package_purchase_id) REFERENCES package_purchases(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS task_offers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    title VARCHAR(120) NOT NULL,
    task_type VARCHAR(24) NOT NULL DEFAULT 'sponsored_visit',
    description TEXT NOT NULL,
    instructions TEXT NOT NULL,
    destination_url VARCHAR(500),
    promo_image_url VARCHAR(500),
    package_key VARCHAR(40) NOT NULL DEFAULT 'whatsapp-earn',
    target_country VARCHAR(3) NOT NULL DEFAULT 'ALL',
    audience VARCHAR(20) NOT NULL DEFAULT 'all_members',
    reward_amount INT NOT NULL,
    budget_amount INT NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    created_by INT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_task_offers_status_created_at (status, created_at),
    INDEX ix_task_offers_target_country (target_country),
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS task_submissions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    task_id INT NOT NULL,
    user_id INT NOT NULL,
    proof TEXT NOT NULL,
    proof_url VARCHAR(500),
    claimed_view_count INT,
    verified_view_count INT,
    reward_amount INT NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    review_note VARCHAR(500),
    reviewed_by INT,
    submitted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at DATETIME,
    reward_credited_at DATETIME,
    CONSTRAINT uq_task_submission_user_task UNIQUE (task_id, user_id),
    INDEX idx_task_submissions_task_status (task_id, status),
    INDEX idx_task_submissions_user_id (user_id),
    INDEX idx_task_submissions_status_submitted_at (status, submitted_at),
    FOREIGN KEY (task_id) REFERENCES task_offers(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL
);
