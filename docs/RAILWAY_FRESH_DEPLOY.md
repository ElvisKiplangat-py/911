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
AUTO_CREATE_TABLES=true
```

Generate `SECRET_KEY` and the Cloudflare origin token with a cryptographically secure random generator. Keep the `SECRET_KEY` stable after deployment: it signs member sessions and encrypts stored Control Center authenticator secrets.

For a fresh production database, `AUTO_CREATE_TABLES=true` creates the current SQLAlchemy model schema on the first app boot. Wait for a successful deployment and confirm the database tables were created, then change it to `false` and redeploy. This is a one-time bootstrap for an empty database; `create_all()` does not migrate columns in an existing schema.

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

## 5. Keep payment methods in a non-live state until configured

The production defaults intentionally do not enable M-PESA; PayPal and Paystack default to sandbox/test. Add and verify each provider's live credentials, HTTPS callbacks/webhooks, and callback secrets before enabling live payments. Do not announce recharges as available until the provider confirms the production setup.

## 6. Attach the public domain and verify

Point the Cloudflare DNS records for `skyviewagencies.com` (and `www`, if used) to the new Railway web service, keep the web records proxied through Cloudflare, and use the matching hostnames in the transform rule. Confirm HTTPS, registration email delivery, Control Center MFA, PostgreSQL persistence, Redis-backed rate limits, and provider callbacks before opening the site to members.

This document describes application configuration. It does not create Railway services, DNS records, provider accounts, or credentials.
