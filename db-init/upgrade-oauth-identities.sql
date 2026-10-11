CREATE TABLE IF NOT EXISTS oauth_identities (
    id INT AUTO_INCREMENT PRIMARY KEY,
    provider VARCHAR(32) NOT NULL,
    provider_user_id VARCHAR(255) NOT NULL,
    user_id INT NOT NULL,
    CONSTRAINT uq_oauth_identity_provider_user UNIQUE (provider, provider_user_id),
    INDEX idx_oauth_identities_user_id (user_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
