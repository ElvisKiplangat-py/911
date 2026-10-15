-- Apply this once to an existing MySQL deployment before deploying the new app.
-- Local development databases receive these tables through db.create_all().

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

CREATE TABLE IF NOT EXISTS task_offers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    title VARCHAR(120) NOT NULL,
    task_type VARCHAR(24) NOT NULL DEFAULT 'sponsored_visit',
    description TEXT NOT NULL,
    instructions TEXT NOT NULL,
    destination_url VARCHAR(500),
    reward_amount INT NOT NULL,
    budget_amount INT NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    created_by INT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_task_offers_status_created_at (status, created_at),
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS task_submissions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    task_id INT NOT NULL,
    user_id INT NOT NULL,
    proof TEXT NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    review_note VARCHAR(500),
    reviewed_by INT,
    submitted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at DATETIME,
    reward_credited_at DATETIME,
    CONSTRAINT uq_task_submission_user_task UNIQUE (task_id, user_id),
    INDEX idx_task_submissions_user_id (user_id),
    INDEX idx_task_submissions_status_submitted_at (status, submitted_at),
    FOREIGN KEY (task_id) REFERENCES task_offers(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL
);
