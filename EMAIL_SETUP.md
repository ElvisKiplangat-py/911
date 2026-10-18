# Email notifications

Withdrawal requests and successful wallet deposits are emailed through the existing SMTP or Resend backend. The default notification recipient is `mymail9115@gmail.com`; override it with `ADMIN_NOTIFICATION_EMAIL` if needed.

## Gmail SMTP

For Gmail, enable 2-Step Verification on the sending Google account and create an App Password in that account's Google security settings. Use the App Password here, not the account's regular password. Google requires 2-Step Verification for App Passwords; the generated password is shown only once, so keep it private.

Add these settings to the private `.env` file:

```dotenv
EMAIL_BACKEND=smtp
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USE_SSL=false
MAIL_USERNAME=your-sending-gmail-address@gmail.com
MAIL_PASSWORD=your-16-character-google-app-password
MAIL_DEFAULT_SENDER=your-sending-gmail-address@gmail.com
ADMIN_NOTIFICATION_EMAIL=mymail9115@gmail.com
MAIL_TIMEOUT=20
```

The sending Gmail account can be separate from the notification recipient. `EMAIL_BACKEND=smtp` is important if `RESEND_API_KEY` is also set, since otherwise the app may select Resend automatically.

## Test password reset locally

Add these local settings to `.env` (keep your Gmail App Password private):

```dotenv
APP_ENV=development
BASE_URL=http://127.0.0.1:5000
EMAIL_BACKEND=smtp
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USE_SSL=false
MAIL_USERNAME=your-sending-gmail-address@gmail.com
MAIL_PASSWORD=your-16-character-google-app-password
MAIL_DEFAULT_SENDER=your-sending-gmail-address@gmail.com
MAIL_TIMEOUT=20
```

Then restart Flask, open the site at `http://127.0.0.1:5000`, choose **Forgot password**, and submit the email address of an existing account. Open the reset message on the same computer and use the link within 15 minutes. Check Spam if it is not in the inbox. The app deliberately shows the same response whether or not the account exists.

For local work, keep payment providers in sandbox mode. In particular, set `PAYPAL_ENV=sandbox` (and use sandbox credentials or leave PayPal unconfigured); the app refuses to start with live PayPal credentials in development.

Restart the Flask app after updating `.env`. Keep `.env` private and never commit or share the App Password.

If the app is deployed, set the same variables in the hosting provider's secret/environment settings. The email links use `BASE_URL`, so set it to the deployed HTTPS address.
