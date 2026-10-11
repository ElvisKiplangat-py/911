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
- Control Center sign-in is limited to 8 attempts per account and 30 per IP in 15 minutes. MFA enrollment, loan review, the review queue, and admin logout have their own limits.
- Flask-Limiter uses `RATELIMIT_STORAGE_URI`. The in-memory default is for local development only. Production and multi-worker deployments should set this to a shared Redis service so workers enforce the same limits.
- Per-account limits reduce password guessing even when an attacker changes IPs. IP limits are intentionally higher to reduce lockouts for people sharing a school, office, or carrier network.

## DDoS protection

Put the public site behind Cloudflare with its proxy enabled, DDoS protection, and suitable WAF/rate-limit rules. Restrict the origin firewall so web traffic can reach it only from Cloudflare's published IP ranges; otherwise attackers can bypass the proxy and spoof forwarded-IP headers. Enable `TRUST_CLOUDFLARE_IP_HEADER=true` only after that origin restriction is in place. Use HTTPS between Cloudflare and the origin with Full (strict) TLS.

Cloudflare and origin firewall settings must be applied in the hosting and DNS accounts. Application-level rate limiting cannot absorb a network-level flood.

## Logging and monitoring

The app writes security events to its normal application logger, including failed logins, MFA failures, denied admin access, expired sessions, and rate-limit breaches. These entries include the request path and client IP, and exclude passwords and authenticator codes.

Export application and Cloudflare security logs to a monitored log service. Configure alerts for repeated login/MFA failures, repeated 429 responses, admin access denials, and unusual traffic spikes. The application emits events; alert delivery is configured in the hosting/log-monitoring service.

## Existing database deployment

Before deploying this change to an existing MySQL/MariaDB database, apply `db-init/upgrade-admin-security.sql`. Then install dependencies from `requirements.txt`, configure `ADMIN_EMAILS`, `SECRET_KEY`, and a shared `RATELIMIT_STORAGE_URI`, and restart the application. On the first admin sign-in at `/control-center`, follow the TOTP enrollment steps.
