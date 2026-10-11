-- Run once against an existing MySQL/MariaDB database before deploying agent appeals.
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
