-- Apply after upgrade-packages-tasks.postgresql.sql and before deploying
-- WhatsApp view tasks. This adds the WhatsApp campaign and manual-review fields.
-- Existing task offers keep the all_members audience. Legacy WhatsApp offers
-- move to matching standalone tiers so a regular task pass cannot unlock them.
-- Existing submissions remain unchanged; view-count fields are used only by
-- whatsapp_views tasks.
ALTER TABLE agent_applications
    ADD COLUMN IF NOT EXISTS fee_waiver_requested_at TIMESTAMP WITHOUT TIME ZONE NULL;

ALTER TABLE task_offers
    ADD COLUMN IF NOT EXISTS promo_image_url VARCHAR(500) NULL,
    ADD COLUMN IF NOT EXISTS audience VARCHAR(20) NOT NULL DEFAULT 'all_members';

ALTER TABLE task_submissions
    ADD COLUMN IF NOT EXISTS proof_url VARCHAR(500) NULL,
    ADD COLUMN IF NOT EXISTS claimed_view_count INTEGER NULL,
    ADD COLUMN IF NOT EXISTS verified_view_count INTEGER NULL;

-- Migrate legacy WhatsApp campaigns from regular-pass keys to the equivalent
-- WhatsApp tier, so buying a regular task pass alone cannot unlock them.
UPDATE task_offers
SET package_key = CASE package_key
    WHEN 'whatsapp-earn' THEN 'whatsapp-quantum'
    WHEN 'authorized-agent' THEN 'whatsapp-compliance'
    WHEN 'investment-plan' THEN 'whatsapp-dominance'
END
WHERE task_type = 'whatsapp_views'
  AND package_key IN ('whatsapp-earn', 'authorized-agent', 'investment-plan');
