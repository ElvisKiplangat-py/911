-- Run against an existing MySQL/MariaDB database before deploying active-member presence.
CREATE TABLE IF NOT EXISTS active_sessions (
    session_key CHAR(64) PRIMARY KEY,
    user_id INT NOT NULL,
    last_seen_at DATETIME NOT NULL,
    INDEX idx_active_sessions_user_seen (user_id, last_seen_at),
    INDEX idx_active_sessions_last_seen_at (last_seen_at),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
