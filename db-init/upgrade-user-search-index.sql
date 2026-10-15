-- Add an index for exact username lookups without failing if it already exists.
SET @has_user_name_index = (
    SELECT COUNT(*)
    FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'users'
      AND index_name = 'idx_users_full_name'
);
SET @create_user_name_index = IF(
    @has_user_name_index = 0,
    'CREATE INDEX idx_users_full_name ON users (full_name)',
    'SELECT 1'
);
PREPARE user_name_index_stmt FROM @create_user_name_index;
EXECUTE user_name_index_stmt;
DEALLOCATE PREPARE user_name_index_stmt;
