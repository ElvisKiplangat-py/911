-- Apply to Railway PostgreSQL before deploying the updated task-pass prices
-- and daily reward rules.
-- PackagePurchase rows are historical charges and are intentionally unchanged.
-- Already-approved submissions are historical credits and are intentionally
-- unchanged. Pending regular submissions and offers use the current pass rate.

UPDATE task_offers
SET reward_amount = CASE package_key
    WHEN 'whatsapp-earn' THEN 100
    WHEN 'authorized-agent' THEN 250
    WHEN 'investment-plan' THEN 350
    ELSE reward_amount
END
WHERE task_type <> 'whatsapp_views'
  AND package_key IN ('whatsapp-earn', 'authorized-agent', 'investment-plan');

UPDATE task_submissions AS submissions
SET reward_amount = CASE offers.package_key
    WHEN 'whatsapp-earn' THEN 100
    WHEN 'authorized-agent' THEN 250
    WHEN 'investment-plan' THEN 350
    ELSE submissions.reward_amount
END
FROM task_offers AS offers
WHERE offers.id = submissions.task_id
  AND offers.task_type <> 'whatsapp_views'
  AND offers.package_key IN ('whatsapp-earn', 'authorized-agent', 'investment-plan')
  AND submissions.status = 'pending';

CREATE INDEX IF NOT EXISTS idx_task_submissions_user_status_submitted
    ON task_submissions (user_id, status, submitted_at);
