-- Run once against an existing MySQL/MariaDB database before deploying withdrawals.
CREATE TABLE IF NOT EXISTS withdrawal_requests (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    amount INT NOT NULL,
    phone VARCHAR(20) NOT NULL,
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
