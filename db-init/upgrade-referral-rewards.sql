-- Run once against an existing MySQL database before deploying referral attribution/rewards.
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
    CONSTRAINT uq_referral_reward_role UNIQUE (referral_id, recipient_role),
    FOREIGN KEY (referral_id) REFERENCES referrals(id) ON DELETE CASCADE,
    FOREIGN KEY (recipient_user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (source_payment_id) REFERENCES payments(id) ON DELETE SET NULL
);
