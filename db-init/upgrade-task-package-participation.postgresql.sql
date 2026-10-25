-- Add a member's single selected task package bracket.
-- Apply this migration to Railway PostgreSQL before deploying the code change.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS selected_task_package_key VARCHAR(40);
