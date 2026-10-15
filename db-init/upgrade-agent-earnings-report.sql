-- Add the date-range index used by the weekly agent earnings report.
SET @has_agent_earnings_index = (
    SELECT COUNT(*)
    FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'referral_rewards'
      AND index_name = 'idx_referral_rewards_role_created_recipient'
);
SET @create_agent_earnings_index = IF(
    @has_agent_earnings_index = 0,
    'CREATE INDEX idx_referral_rewards_role_created_recipient ON referral_rewards (recipient_role, created_at, recipient_user_id)',
    'SELECT 1'
);
PREPARE agent_earnings_index_stmt FROM @create_agent_earnings_index;
EXECUTE agent_earnings_index_stmt;
DEALLOCATE PREPARE agent_earnings_index_stmt;
