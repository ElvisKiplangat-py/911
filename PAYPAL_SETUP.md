# PayPal checkout setup

PayPal checkout is implemented in sandbox mode. It creates an order on the server, sends the member to PayPal, verifies and captures the approved order on the server, then credits the existing KES wallet. Referral rewards, agent earnings, and deposit email notifications use the same flow as confirmed M-PESA deposits.

## Sandbox setup

1. Sign in to the [PayPal Developer Dashboard](https://developer.paypal.com/dashboard/).
2. Open **Apps & Credentials** and select **Sandbox**. Create a REST app, then open the app details and copy its **Client ID** and **Secret**. Add them to the PayPal section of the project’s `.env` file:

   ```dotenv
   PAYPAL_ENV=sandbox
   PAYPAL_CLIENT_ID=your-sandbox-client-id
   PAYPAL_CLIENT_SECRET=your-sandbox-client-secret
   ```

3. Keep `PAYPAL_ENV=sandbox`. `PAYPAL_KES_PER_USD` is already set in the current local `.env`; it controls how the KES wallet deposit is converted into the USD PayPal charges. `DISPLAY_KES_PER_USD` can stay blank to use that same rate. The app saves the applied quote with each payment. Review the USD amount shown by PayPal before approving.
4. In the receiving PayPal Business account, configure Payment Receiving Preferences to automatically accept or convert USD payments. PayPal notes that payments in a currency the account does not hold can remain pending until manually accepted.
5. In **Testing Tools > Sandbox Accounts**, create or open a **Personal** sandbox account. Use its email and password as the buyer when the checkout page opens. Do not use a real PayPal account or real money for this test.
6. Save `.env` and restart the Flask app so it loads the credentials. In Sky View Agency, open **Deposit**, choose **PayPal**, enter an amount, and continue. Approve the payment as the sandbox buyer. PayPal should return to the site, which verifies the capture and then opens the payment success page. Confirm the wallet balance and deposit activity updated. You can also cancel checkout to confirm that no wallet credit is added.
7. Optional: for recovery if a member closes checkout after approval, create a sandbox webhook pointing to `https://your-public-domain/payments/paypal/webhook`. Subscribe to `CHECKOUT.ORDER.APPROVED` and `PAYMENT.CAPTURE.COMPLETED`, then save its webhook ID as `PAYPAL_WEBHOOK_ID`. PayPal requires a public HTTPS URL for webhook delivery, so this step is for a deployed site or a public HTTPS tunnel. Webhooks are not required for the local checkout and return flow.

Keep the PayPal secret in server environment settings. Do not put it in frontend code or commit it.

## Country and currency display

Members select a country during registration. Existing accounts without a saved country are prompted once to finish setup. Kenya-based accounts see KES; accounts in other countries see USD equivalents, while wallet records and settlement calculations remain in KES. Task offers can be targeted to one country or all countries from the Control Center.

Set `DISPLAY_KES_PER_USD` in the server environment to the current KES value for one USD. If it is blank, the app uses `PAYPAL_KES_PER_USD` for display conversion. This rate is required to show converted USD values and to accept USD-denominated amount inputs. Keep it aligned with the quote used for PayPal deposits.

For an existing MySQL database, apply `db-init/upgrade-country-task-targeting.sql` once. For PostgreSQL, apply `db-init/upgrade-country-task-targeting.postgres.sql`. Local SQLite development adds these columns automatically.

## Existing production database

Apply `db-init/upgrade-paypal-payments.sql` once before deploying the updated app. A new database created from `db-init/init.sql` already has the required columns.

## Going live later

Only after sandbox payments have been checked, use live app credentials, a live webhook ID, and `PAYPAL_ENV=live` with `APP_ENV=production`. PayPal order checkout is sent in USD; `PAYPAL_KES_PER_USD` remains the app’s explicit conversion quote because PayPal’s standard Orders currency list does not include KES.
