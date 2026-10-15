-- Create the auditable 85% commission ledger for confirmed referred-user deposits.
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
