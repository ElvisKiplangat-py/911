# What actually protects your Flask admin portal?

The Control Center uses multiple layers of protection. Its URL is not treated as a secret or an access control.

## Authentication and authorization

- Admins open `/control-center` and sign in with their existing account email and password.
- The first successful admin sign-in leads to TOTP authenticator enrollment. The portal remains locked until the authenticator code is verified.
- MFA secrets are encrypted in the database using the Flask `SECRET_KEY`. A verified one-time code cannot be replayed, and admin sessions expire after 30 minutes.
- Privileges are stored as explicit `admin` rows in `user_roles`. At startup, accounts listed in `ADMIN_EMAILS` are provisioned with that role. Removing an email from that setting does not revoke an existing database role; revoke access by deleting that user's `admin` row from `user_roles`.
- Every Control Center page and action checks the signed-in user's database role and verified MFA session. Loan decisions also require CSRF validation.
- Set a unique, high-entropy `SECRET_KEY` in production. Changing it invalidates sessions and prevents decrypting existing MFA secrets, so admins must enroll again.

## Rate limiting

- Main-site password login is limited to 10 attempts per account in 15 minutes and 100 attempts per IP in one hour.
- Registration is limited to 5 attempts per email and 30 per IP each hour. Password reset requests are limited to 3 per email and 10 per IP each hour; reset submissions are separately limited by reset token and IP.
- Deposit prompt requests are limited to 5 per signed-in account and 20 per IP each hour. Support chat is limited to 5 requests per account each minute and 60 per IP each hour. JSON and form requests have a 2 MB body ceiling; chat messages are capped at 4,000 characters and the model call times out after 20 seconds.
- State-changing account, payment, package, and support requests require a session CSRF token. Password reset responses do not disclose whether an email address has an account.
- Control Center sign-in is limited to 8 attempts per account and 30 per IP in 15 minutes. MFA enrollment, loan review, the review queue, and admin logout have their own limits.
- Flask-Limiter uses `RATELIMIT_STORAGE_URI`. The in-memory default is for local development only. Production and multi-worker deployments should set this to a shared Redis service so workers enforce the same limits.
- The production container sets `APP_ENV=production` and refuses to start with in-memory rate limiting, SQLite, a missing `SECRET_KEY`, or an HTTP `BASE_URL`. Production requires `MPESA_ENV=production` and never silently falls back to Safaricom's sandbox; M-PESA itself remains disabled until explicitly enabled. When enabled, production requires live Daraja credentials, a non-sandbox shortcode, and a random `MPESA_CALLBACK_TOKEN` of at least 32 characters. The app adds the token to the configured Daraja callback URL and checks each successful callback's amount and phone against the pending payment before crediting. When M-PESA is disabled, its checkout is unavailable and callback requests are rejected. Paystack and PayPal settings are independent. Redact callback query strings in proxy/access logs.
- The Docker build excludes `.env`, local database files, git metadata, and developer-only files. Local Compose explicitly uses development mode and maps host port 5000 to the container's port 8080.
- Database connection pool size and overflow can be tuned with `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, and `DB_POOL_TIMEOUT`. Gunicorn uses two workers and four threads by default; scale these against the database connection budget and host CPU/memory.
- Per-account limits reduce password guessing even when an attacker changes IPs. IP limits are intentionally higher to reduce lockouts for people sharing a school, office, or carrier network.

## DDoS protection

Put the public site behind Cloudflare with its proxy enabled, DDoS protection, and suitable WAF/rate-limit rules. Requests that bypass Cloudflare must not be able to supply trusted proxy headers. For Railway, configure a Cloudflare Request Header Transform Rule to set `X-SVA-Origin-Token` to a private random value, and require that same value in the app using `CLOUDFLARE_ORIGIN_TOKEN`. The rule must match the production hostname and set the value (overwriting any visitor-supplied value). The app rejects requests without the token while country verification is enabled. On hosts that support ingress firewall rules, restrict origin access to Cloudflare's published IP ranges as an additional layer. Follow Railway's current Cloudflare SSL/TLS guidance for proxied custom domains.

Cloudflare and origin firewall settings must be applied in the hosting and DNS accounts. Application-level rate limiting cannot absorb a network-level flood.

## Registration location checks

Country verification defaults to enabled in production. It compares the selected country during registration or OAuth account setup with Cloudflare's `CF-IPCountry` header. To deploy temporarily before Cloudflare is configured, set `COUNTRY_LOCATION_ENFORCEMENT=false`. Users can still select their country, but the app will not verify it against their IP; location-based payment options will therefore follow the country on the account. Do not set `TRUST_CLOUDFLARE_IP_HEADER=true` during this temporary phase.

To enable verification on Railway, configure the domain to use Cloudflare's proxy, enable **Network > IP Geolocation**, and create a Request Header Transform Rule for the production hostname that sets `X-SVA-Origin-Token` to a private random value. Set the same value in Railway as `CLOUDFLARE_ORIGIN_TOKEN`, and set `COUNTRY_LOCATION_ENFORCEMENT=true` and `TRUST_CLOUDFLARE_IP_HEADER=true`. The app refuses to start if the token is missing or too short and rejects requests that did not pass through the matching Cloudflare rule. See [Cloudflare's header reference](https://developers.cloudflare.com/fundamentals/reference/http-headers/), [IP geolocation guide](https://developers.cloudflare.com/network/ip-geolocation/), and [request header transform rules](https://developers.cloudflare.com/rules/transform/request-header-modification/).

When verification is enabled, this is an IP-based location estimate, not GPS or proof of nationality. VPNs and proxies can change the detected country. If Cloudflare cannot provide a supported country code, registration is blocked until the location can be checked. Local development leaves this check off unless explicitly enabled, because localhost has no public location.

The app also sends basic browser security headers, including content-type sniffing protection, clickjacking protection, a restrictive referrer policy, and HSTS in production. These headers reduce browser-side exposure; they do not prevent volumetric DDoS attacks.

## Logging and monitoring

The app writes security events to its normal application logger, including failed logins, MFA failures, denied admin access, expired sessions, and rate-limit breaches. These entries include the route pattern and client IP, and exclude passwords, reset tokens, and authenticator codes.

Export application and Cloudflare security logs to a monitored log service. Configure alerts for repeated login/MFA failures, repeated 429 responses, admin access denials, and unusual traffic spikes. The application emits events; alert delivery is configured in the hosting/log-monitoring service.

## Existing database deployment

Before deploying this change to an existing MySQL/MariaDB database, apply `db-init/upgrade-admin-security.sql` and `db-init/upgrade-user-search-index.sql`. Then install dependencies from `requirements.txt`, configure `APP_ENV=production`, `MPESA_ENV=production`, `BASE_URL` with the public HTTPS site address, `ADMIN_EMAILS`, a unique `SECRET_KEY`, and a shared `RATELIMIT_STORAGE_URI` such as a private Redis service. Keep `MPESA_ENABLED=false` until live Daraja credentials and a 32-character-or-longer `MPESA_CALLBACK_TOKEN` are ready. Set it to `true` only when M-PESA callbacks can be authenticated. On the first admin sign-in at `/control-center`, follow the TOTP enrollment steps.

## Capacity expectations

Thousands of registered accounts do not by themselves imply a crash. Capacity depends on simultaneous requests, database size and connection limits, host resources, and external service latency. The default container has two Gunicorn workers with four threads each and synchronously waits on M-PESA and model-provider requests. Use a managed SQL database, Redis, a reverse proxy/load balancer, metrics and alerts, and scale worker/instance counts within the database connection budget. No representative production load test has been run, so concurrency limits still need to be measured in a staging environment before a large launch.

## Task previews

The three task formats shown on Packages are previews only. No advertiser/video/survey provider or reward payout integration is connected. They are unavailable and their timers/rating controls do not credit the wallet. Do not advertise or accept payment for task earnings until the provider, verification, and payout flows exist and have been tested.
