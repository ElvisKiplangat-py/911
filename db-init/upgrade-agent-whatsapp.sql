-- Run once against an existing MySQL/MariaDB database before deploying agent WhatsApp support.
-- Ensure agent_applications exists first by applying upgrade-agent-applications.sql if needed.
ALTER TABLE agent_applications
    ADD COLUMN whatsapp_phone VARCHAR(20) NULL AFTER phone,
    ADD COLUMN whatsapp_contact_consent_at DATETIME NULL AFTER whatsapp_phone;
