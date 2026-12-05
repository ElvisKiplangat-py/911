# Sky View Agency

Sky View Agency is a Flask web application for wallet activity, recharge tracking, account support, and admin-reviewed account requests. The repository includes the customer-facing site and a protected Control Center for staff.

## Features

- Account registration, login, password recovery, and Google sign-in
- Wallet ledger and recharge history
- M-PESA STK Push, Paystack hosted card checkout, and PayPal checkout integrations
- Referral and agent account workflows
- Admin review queues for loans, withdrawals, agent applications, and task submissions
- Purchased regular task passes and WhatsApp Earn campaigns with manual view verification and campaign budget caps
- Authenticator-based MFA and role checks for the Control Center
- Country-aware task and currency display
- Public service guide describing wallet funding, prices, reviews, withdrawal rules, and payment support

Payment providers require valid credentials, callback configuration, and provider-side approval. WhatsApp campaign views are reviewed manually from submitted evidence; the app does not use a WhatsApp API to independently count status views.

## Local development

The app uses a local SQLite database by default. If database environment variables are set, it uses the configured MySQL or PostgreSQL database instead.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python app.py
```

Open `http://127.0.0.1:5000`. The example configuration leaves payment providers disabled. To use a local MariaDB or another external service, add its local credentials to `.env`; never commit that file. The public `/how-it-works` page explains the website's current products and wallet flow without requiring an account.

For database access, see [LOCAL_DATABASE_GUIDE.md](LOCAL_DATABASE_GUIDE.md). Payment setup notes are in [PAYPAL_SETUP.md](PAYPAL_SETUP.md) and [EMAIL_SETUP.md](EMAIL_SETUP.md).

For a new Railway project with a genuinely empty PostgreSQL database, follow [RAILWAY_FRESH_DEPLOY.md](docs/RAILWAY_FRESH_DEPLOY.md). It covers the one-time schema bootstrap, required production services, Cloudflare country verification, email verification, and safe payment-provider setup.

## Database changes

Database creation and upgrade scripts live in `db-init/`. Local development can create missing tables automatically. For an existing MySQL or PostgreSQL deployment, review and apply the matching migration scripts for the code version being deployed; do not run every migration blindly. Country-specific withdrawal destinations require `upgrade-withdrawal-payout-method.sql` (MySQL/MariaDB) or `upgrade-withdrawal-payout-method.postgres.sql` (PostgreSQL).

For PostgreSQL task passes and WhatsApp Earn, verify the base `users` and `agent_applications` tables exist, then apply the applicable scripts in this order before deploying: `upgrade-packages-tasks.postgresql.sql`, `upgrade-country-task-targeting.postgres.sql`, `upgrade-task-package-participation.postgresql.sql`, `upgrade-agent-fee-waivers.postgresql.sql`, `upgrade-whatsapp-earning-tasks.postgresql.sql`, `upgrade-daily-vouchers.postgresql.sql`, and `upgrade-task-pass-daily-rewards.postgresql.sql`. The WhatsApp migration maps any legacy WhatsApp campaigns from regular task pass keys to the corresponding standalone tier so regular pass ownership alone cannot unlock them. The last script updates regular task offers and pending regular submissions to the current daily rates; package purchase records and already-approved earnings remain historical. WhatsApp campaigns use `task_offers`, `task_submissions`, and `package_purchases`; their evidence, view counts, audience, and campaign image fields are added by the WhatsApp migration. Confirm each script completed before deploying code that depends on it.

For loan repayment deadlines on an existing PostgreSQL database, apply `db-init/upgrade-loan-repayment.postgresql.sql` before deploying. For MySQL/MariaDB, use `db-init/upgrade-loan-repayment.sql`. These migrations leave existing loan requests without retroactive repayment deadlines; new requests record the member’s accepted band term, and the due date starts when the credit is issued.

## Deployment and security

The Docker image runs Gunicorn as an unprivileged user. Production requires a public HTTPS `BASE_URL`, a strong `SECRET_KEY`, a managed SQL database, shared rate-limit storage, and correctly configured payment callbacks. Read [SECURITY.md](SECURITY.md) before exposing the app publicly.

This README describes the application code; it does not certify a production deployment or payment-provider account.
