# Sky View Agency

Sky View Agency is a Flask web application for wallet activity, deposit tracking, account support, and admin-reviewed account requests. The repository includes the customer-facing site and a protected Control Center for staff.

## Features

- Account registration, login, password recovery, and Google sign-in
- Wallet ledger and deposit history
- M-PESA STK Push, Paystack hosted card checkout, and PayPal checkout integrations
- Referral and agent account workflows
- Admin review queues for loans, withdrawals, agent applications, and task submissions
- Authenticator-based MFA and role checks for the Control Center
- Country-aware task and currency display

Payment providers require valid credentials, callback configuration, and provider-side approval. Task and video provider integrations are not connected; preview tasks should not be presented as paid work.

## Local development

The app uses a local SQLite database by default. If database environment variables are set, it uses the configured MySQL or PostgreSQL database instead.

```bash
python3.15 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python app.py
```

Open `http://127.0.0.1:5000`. Set a local `SECRET_KEY` and the credentials for any external service you want to exercise. Keep `.env` out of Git; `.env.example` contains configuration names and safe defaults, not live keys.

For database access, see [LOCAL_DATABASE_GUIDE.md](LOCAL_DATABASE_GUIDE.md). Payment setup notes are in [PAYPAL_SETUP.md](PAYPAL_SETUP.md) and [EMAIL_SETUP.md](EMAIL_SETUP.md).

## Database changes

Database creation and upgrade scripts live in `db-init/`. Local development can create missing tables automatically. For an existing MySQL or PostgreSQL deployment, review and apply the matching migration scripts for the code version being deployed; do not run every migration blindly. Country-specific withdrawal destinations require `upgrade-withdrawal-payout-method.sql` (MySQL/MariaDB) or `upgrade-withdrawal-payout-method.postgres.sql` (PostgreSQL).

## Deployment and security

The Docker image runs Gunicorn as an unprivileged user. Production requires a public HTTPS `BASE_URL`, a strong `SECRET_KEY`, a managed SQL database, shared rate-limit storage, and correctly configured payment callbacks. Read [SECURITY.md](SECURITY.md) before exposing the app publicly.

This README describes the application code; it does not certify a production deployment or payment-provider account.
