# Fresh Railway production deployment

Use this checklist only for a genuinely new, empty Railway PostgreSQL database. If the database contains data, do not enable automatic table creation as a substitute for migrations.

## 1. Create the Railway services

Create a PostgreSQL service, a Redis service, and a web service linked to this repository's `main` branch. The web service uses the repository `Dockerfile`; it binds Gunicorn to Railway's `PORT` and runs as an unprivileged user. Use Railway's private service-variable references for `DATABASE_URL` and `REDIS_URL` rather than public connection URLs.

## 2. Configure production variables before the first deployment

Set these on the web service:

```text
APP_ENV=production
BASE_URL=https://skyviewagencies.com
SECRET_KEY=<unique random value, at least 32 characters>
DATABASE_URL=<Postgres service's private DATABASE_URL reference>
RATELIMIT_STORAGE_URI=<Redis service's private REDIS_URL reference>
ADMIN_EMAILS=importmailandchill@gmail.com
SUPPORT_EMAIL=<monitored public support mailbox>
SUPPORT_PHONE=<monitored public support phone>
COMPANY_LEGAL_NAME=<exact registered legal entity name>
COMPANY_REGISTRATION_NUMBER=<verifiable business registration number>
COMPANY_ADDRESS=<verifiable business address>
AUTO_CREATE_TABLES=true
```

Production startup refuses to proceed without the verified legal name, registration number, address, support email, and support phone. Do not use brand copy or placeholders in these fields. Confirm that the public `/how-it-works`, `/terms`, and `/contact` pages accurately reflect the services, refund handling, and contact channels before enabling payment providers.

Generate `SECRET_KEY` and the Cloudflare origin token with a cryptographically secure random generator. Keep the `SECRET_KEY` stable after deployment: it signs member sessions and encrypts stored Control Center authenticator secrets.

For a fresh production database, `AUTO_CREATE_TABLES=true` creates the current SQLAlchemy model schema on the first app boot. Wait for a successful deployment and confirm the database tables were created, then change it to `false` and redeploy. This is a one-time bootstrap for an empty database; `create_all()` does not migrate columns in an existing schema.

For an existing PostgreSQL database that is not being bootstrapped from empty, apply the migration in `db-init/upgrade-investments.postgresql.sql` before deploying the Investments feature.

Before deploying the loan repayment deadline feature to an existing PostgreSQL database, apply `db-init/upgrade-loan-repayment.postgresql.sql`. Existing loan requests are left without a retroactive repayment date; deadlines apply to new applications that accept the displayed terms.

### How to use variables from the old deployment

The variable-name list is an inventory, not a backup: it does not contain any of the old values. Do not paste old database, Redis, or secret values into the new project.

| Variable group | What to do in the new project |
| --- | --- |
| `APP_ENV`, `BASE_URL`, `ADMIN_EMAILS`, `AUTO_CREATE_TABLES` | Set as shown above. Turn `AUTO_CREATE_TABLES` off after the first successful empty-database bootstrap. |
| `SUPPORT_EMAIL` | Add the monitored public support mailbox. It is required by this version and was not in the old list. |
| `DATABASE_URL`, `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE` | Let the new Railway PostgreSQL service generate these. In the web service, reference its `DATABASE_URL`; do not paste the old connection string. Railway documents these PostgreSQL connection variables and service references in its [PostgreSQL guide](https://docs.railway.com/databases/postgresql). |
| `RATELIMIT_STORAGE_URI`, `REDIS_URL`, `REDIS_PASSWORD`, `REDISHOST`, `REDISPORT`, `REDISUSER`, `REDISPASSWORD` | Let the new Redis service generate its connection details. Point the web service's `RATELIMIT_STORAGE_URI` at the new Redis service's `REDIS_URL` using a Railway reference variable, such as `${{Redis.REDIS_URL}}`. Railway reference variables track the referenced service value; see [Railway's variables guide](https://docs.railway.com/variables). |
| `SECRET_KEY`, `CLOUDFLARE_ORIGIN_TOKEN`, `GOOGLE_CLIENT_SECRET`, `RESEND_API_KEY`, payment-provider secrets | Generate or rotate these for the new setup; do not restore old secrets, especially after the security notice. Keep the new `SECRET_KEY` stable after deployment. |
| `GOOGLE_CLIENT_ID` | It is an identifier rather than a secret. It can remain if you keep the same Google OAuth client, but confirm the production callback URL is authorized and replace the client secret. |
| `GEMINI_MODEL` | Optional model selection, not an API credential. The old list did not include `GEMINI_API_KEY`; without that key, support uses guided answers instead of Gemini. |
| `MPESA_ENV` | Set to `production` in Railway. Production refuses to start with the M-PESA sandbox environment. |
| `MPESA_ENABLED` | Leave `false` until the live Daraja credentials and callback protection below are configured. Enabling it without the required live settings stops startup. |
| `PAYPAL_ENV`, `PAYSTACK_ENV` | Start with `sandbox` and `test`. Use newly issued credentials, then switch to live only after provider approval and callback setup. Leave `PAYSTACK_USD_ENABLED=false` until USD acceptance is confirmed for the account. |
| `DISPLAY_KES_PER_USD`, `PAYPAL_KES_PER_USD` | Recheck the current conversion setting before launch and keep the two rates aligned; do not assume an old quote is still current. |
| `WEB_CONCURRENCY`, provider timeouts and base URLs | These are ordinary settings. Reuse only after checking they still suit the new services. Use `2` for `WEB_CONCURRENCY`, or leave it unset; the Docker startup normalizes an empty value to `2`. `RESEND_API_BASE` and its timeout can use the defaults in the guide. |
| `PGDATA`, `POSTGRES_*`, `RAILWAY_DEPLOYMENT_DRAINING_SECONDS`, `SSL_CERT_DAYS` | These are not application settings this Flask service needs. Leave Railway/service-managed values to the relevant Railway service rather than adding them to the web service. |

The old variable list is also missing optional `PAYPAL_WEBHOOK_ID`, `GEMINI_API_KEY`, Turnstile keys, and M-PESA credentials. Add an integration's credentials only when you are configuring and testing that integration.

## 3. Configure Cloudflare before opening registration

The app enforces country verification by default in production. Before public use, proxy the site through Cloudflare and set:

```text
TRUST_CLOUDFLARE_IP_HEADER=true
CLOUDFLARE_ORIGIN_TOKEN=<same random value used in the Cloudflare rule>
COUNTRY_LOCATION_ENFORCEMENT=true
```

Enable Cloudflare IP Geolocation and create a Request Header Transform Rule for the site hostnames that sets `X-SVA-Origin-Token` to the same secret value. If Cloudflare is not ready on the first boot, set `COUNTRY_LOCATION_ENFORCEMENT=false` temporarily; country verification will be off until Cloudflare is configured and the setting is restored to `true`.

## 4. Configure email and admin access

Production always requires member email verification. Before allowing registrations, configure a Resend API key and a sender address verified by Resend:

```text
RESEND_API_KEY=<Resend API key>
RESEND_FROM_EMAIL=<verified sender address>
```

Set `SUPPORT_EMAIL` to the monitored public support mailbox before the production service starts. Production startup stops if this is missing, so the previous personal address is never exposed by the live site. Set `ADMIN_NOTIFICATION_EMAIL` separately if admin alerts should go to a different inbox.

Register `importmailandchill@gmail.com` through the site after the first deployment. The configured address receives the admin role during account creation. Confirm its email, then sign in at `/control-center` and complete authenticator setup. Do not change `SECRET_KEY` after enrolling the authenticator.

## 5. Configure live payment methods only after provider approval

The production app selects Safaricom's live API by default and refuses to run against the M-PESA sandbox. M-PESA checkout remains disabled until `MPESA_ENABLED=true`. Before enabling it, add the live Daraja values directly in Railway Variables:

```text
MPESA_ENV=production
MPESA_ENABLED=true
MPESA_CONSUMER_KEY=<live Daraja consumer key>
MPESA_CONSUMER_SECRET=<live Daraja consumer secret>
MPESA_SHORTCODE=<production Paybill or Till number>
MPESA_PASSKEY=<passkey issued for that production shortcode>
MPESA_TRANSACTION_TYPE=CustomerPayBillOnline
MPESA_CALLBACK_URL=https://skyviewagencies.com/payments/mpesa/callback
MPESA_CALLBACK_TOKEN=<unique random secret, at least 32 characters>
```

Use the exact transaction type that matches the shortcode issued by Safaricom (Paybill versus Till), and use the matching production passkey. `174379` is the sandbox test shortcode and is rejected when production M-PESA is enabled. Never copy sandbox keys or passkeys into production. Keep `MPESA_ENABLED=false` until Safaricom has approved live Daraja access and you have confirmed the credentials and callback URL; the app fails startup if required live settings are missing. PayPal and Paystack are separate integrations and their environment settings are not changed by `MPESA_ENV`.

## 6. Attach the public domain and verify

Point the Cloudflare DNS records for `skyviewagencies.com` (and `www`, if used) to the new Railway web service, keep the web records proxied through Cloudflare, and use the matching hostnames in the transform rule. Confirm HTTPS, registration email delivery, Control Center MFA, PostgreSQL persistence, Redis-backed rate limits, and provider callbacks before opening the site to members.

This document describes application configuration. It does not create Railway services, DNS records, provider accounts, or credentials.
