-- Apply once to an existing MySQL deployment after upgrade-packages-tasks.sql.
-- Snapshot old task rewards first so pending approvals and wallet history keep
-- their original amount. Existing tasks become KES 6,000 bracket tasks; new
-- tasks use the fixed payout for the bracket selected by an admin.

ALTER TABLE task_offers
    ADD COLUMN package_key VARCHAR(40) NOT NULL DEFAULT 'whatsapp-earn';

ALTER TABLE task_submissions
    ADD COLUMN reward_amount INT NULL;

UPDATE task_submissions AS submissions
JOIN task_offers AS offers ON offers.id = submissions.task_id
SET submissions.reward_amount = offers.reward_amount;

UPDATE task_offers
SET reward_amount = 450
WHERE package_key = 'whatsapp-earn';

ALTER TABLE task_submissions
    MODIFY COLUMN reward_amount INT NOT NULL;

ALTER TABLE task_submissions
    ADD INDEX idx_task_submissions_task_status (task_id, status);
