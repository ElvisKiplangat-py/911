# Email notifications

Password-reset emails, successful-deposit notices, and withdrawal notices are sent through the Resend API.

## Configure Resend

1. Create a Resend API key with permission to send email.
2. Verify the sender domain in Resend, then use an address on that verified domain as the sender.
3. Add these settings to the private `.env` file:

```dotenv
RESEND_API_KEY=re_your_api_key
RESEND_FROM_EMAIL="Sky View Agency <support@your-verified-domain.example>"
RESEND_API_BASE=https://api.resend.com
RESEND_REQUEST_TIMEOUT=20
BASE_URL=http://127.0.0.1:5000
ADMIN_NOTIFICATION_EMAIL=your-notification-address@example.com
```

Replace the example sender with an address on your verified domain. `ADMIN_NOTIFICATION_EMAIL` receives deposit and withdrawal notifications. It can be a different address from the sender. The website's public support address is configured separately with `SUPPORT_EMAIL`.

## Test password reset locally

Restart Flask after setting the Resend values. Open `http://127.0.0.1:5000`, choose **Forgot password**, and submit the email address of an existing account. Check the inbox and Spam folder. The reset link is valid for 15 minutes and opens on the same computer when using the local `BASE_URL`.

The app deliberately shows the same response whether or not an account exists. Resend must accept the sender and recipient for delivery to succeed; inspect the Resend email logs if the site reports that sending failed.

For local work, keep payment providers in sandbox mode. In particular, set `PAYPAL_ENV=sandbox` (and use sandbox credentials or leave PayPal unconfigured); the app refuses to start with live PayPal credentials in development.

Keep `.env` private. Remove the previous backend-selection and mail-server settings from it; they are no longer used. For deployment, set the Resend values in the hosting provider's secret/environment settings and set `BASE_URL` to the deployed HTTPS address.
