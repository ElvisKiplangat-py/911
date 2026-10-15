# Email notifications

Withdrawal requests and successful wallet deposits are emailed through the existing SMTP or Resend backend. The default notification recipient is `mymail9115@gmail.com`; override it with `ADMIN_NOTIFICATION_EMAIL` if needed.

## Gmail SMTP

For Gmail, enable 2-Step Verification on the sending Google account and create an App Password in that account's Google security settings. Use the App Password here, not the account's regular password.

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
```

The sending Gmail account can be separate from the notification recipient.

Restart the Flask app after updating `.env`. Keep `.env` private and never commit or share the App Password.

If the app is deployed, set the same variables in the hosting provider's secret/environment settings. The email links use `BASE_URL`, so set it to the deployed HTTPS address.
