import atexit
import os
import tempfile
import time
import unittest
from decimal import Decimal
from unittest.mock import patch


test_db_fd, test_db_path = tempfile.mkstemp(prefix="skyview-paypal-", suffix=".db")
os.close(test_db_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{test_db_path}"
os.environ["APP_ENV"] = "development"
os.environ["AUTO_CREATE_TABLES"] = "true"
os.environ["SECRET_KEY"] = "paypal-payment-test-secret"

from app import (  # noqa: E402
    APIKey,
    AgentDepositCommission,
    PackagePurchase,
    Payment,
    Referral,
    ReferralReward,
    TaskOffer,
    TaskSubmission,
    User,
    UserRole,
    app,
    bcrypt,
    db,
    parse_user_amount_to_kes,
    wallet_summary_for_user,
)


def cleanup_test_database():
    with app.app_context():
        db.engine.dispose()
    if os.path.exists(test_db_path):
        os.unlink(test_db_path)


atexit.register(cleanup_test_database)


class PayPalPaymentTests(unittest.TestCase):
    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()
        self.user = User("PayPal Member", "paypal-member@example.test", "test-hash")
        self.user.country_code = "US"
        db.session.add(self.user)
        db.session.commit()
        self.user_id = self.user.id
        app.config.update(
            PAYPAL_ENV="sandbox",
            PAYPAL_CLIENT_ID="sandbox-client-id",
            PAYPAL_CLIENT_SECRET="sandbox-client-secret",
            PAYPAL_WEBHOOK_ID="sandbox-webhook-id",
            PAYPAL_KES_PER_USD="150",
            DISPLAY_KES_PER_USD="150",
        )
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = str(self.user_id)
            session["_fresh"] = True
            session["csrf_token"] = "test-csrf-token"

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def create_pending_payment(self, amount=1500, provider_amount="10.00", order_id="ORDER-TEST-1"):
        payment = Payment(
            user_id=self.user_id,
            phone="PayPal",
            amount=amount,
            payment_type="wallet_deposit",
            payment_method="paypal",
            status="pending",
            checkout_request_id=order_id,
            provider_amount=Decimal(provider_amount),
            provider_currency="USD",
            exchange_rate=Decimal("150.0000"),
        )
        db.session.add(payment)
        db.session.commit()
        return payment

    @staticmethod
    def completed_order(order_id, payment_id, provider_amount="10.00"):
        return {
            "id": order_id,
            "status": "COMPLETED",
            "purchase_units": [{
                "custom_id": str(payment_id),
                "amount": {"currency_code": "USD", "value": provider_amount},
                "payments": {"captures": [{
                    "id": "CAPTURE-TEST-1",
                    "status": "COMPLETED",
                    "amount": {"currency_code": "USD", "value": provider_amount},
                }]},
            }],
        }

    def test_order_creation_saves_fixed_kes_usd_quote(self):
        with patch("app.paypal_json_request", return_value={
            "id": "ORDER-TEST-1",
            "links": [{"rel": "approve", "href": "https://www.sandbox.paypal.com/checkout/now?token=ORDER-TEST-1"}],
        }) as paypal_request:
            response = self.client.post(
                "/payments/paypal/order",
                json={"amount": 10.00},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["amount_usd"], "10.00")
        self.assertIn("/v2/checkout/orders", paypal_request.call_args.args[1])
        payment = Payment.query.one()
        self.assertEqual(payment.payment_method, "paypal")
        self.assertEqual(payment.amount, 1500)
        self.assertEqual(payment.provider_amount, Decimal("10.00"))
        self.assertEqual(payment.exchange_rate, Decimal("150.0000"))
        self.assertEqual(payment.status, "pending")

    def test_login_saves_selected_country_and_usd_input_converts_to_kes(self):
        self.user.password_hash = bcrypt.generate_password_hash("StrongPass!123").decode("utf-8")
        self.user.country_code = None
        db.session.commit()
        app.config["DISPLAY_KES_PER_USD"] = "150"
        client = app.test_client()
        with client.session_transaction() as session:
            session["csrf_token"] = "login-country-test-token"

        response = client.post("/", data={
            "action": "login",
            "email": self.user.email,
            "password": "StrongPass!123",
            "csrf_token": "login-country-test-token",
        })
        self.assertEqual(response.status_code, 302)
        selection_response = client.post("/country-selection", data={
            "country_code": "US",
            "csrf_token": "login-country-test-token",
        })
        self.assertEqual(selection_response.status_code, 302)
        db.session.expire_all()
        self.assertEqual(db.session.get(User, self.user_id).country_code, "US")
        settings_response = client.get("/account-settings")
        self.assertEqual(settings_response.status_code, 200)
        self.assertIn(b"United States", settings_response.data)
        self.assertIn(b"USD", settings_response.data)
        with app.test_request_context("/"):
            from flask_login import login_user
            login_user(db.session.get(User, self.user_id))
            self.assertEqual(parse_user_amount_to_kes("10.00", allow_decimals=True), 1500)

    def test_task_board_filters_by_country_and_submit_route_enforces_target(self):
        self.user.country_code = "US"
        self.user.selected_task_package_key = "whatsapp-earn"
        db.session.add(PackagePurchase(
            user_id=self.user_id,
            package_key="whatsapp-earn",
            package_name="Starter Task Pass",
            amount=2000,
        ))
        db.session.add_all([
            TaskOffer(
                title="United States offer", task_type="other", description="A task for United States users.",
                instructions="Complete this offer and provide proof.", package_key="whatsapp-earn",
                target_country="US", reward_amount=100, budget_amount=200, status="active",
            ),
            TaskOffer(
                title="Kenya only offer", task_type="other", description="A task for Kenyan users only.",
                instructions="Complete this offer and provide proof.", package_key="whatsapp-earn",
                target_country="KE", reward_amount=100, budget_amount=200, status="active",
            ),
        ])
        db.session.commit()
        response = self.client.get("/packages")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"United States offer", response.data)
        self.assertNotIn(b"Kenya only offer", response.data)
        self.assertIn(b"USD 0.67", response.data)

        kenya_offer = TaskOffer.query.filter_by(target_country="KE").one()
        response = self.client.post(
            f"/tasks/{kenya_offer.id}/submit",
            data={"proof": "I completed the task and this is my proof.", "csrf_token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TaskSubmission.query.count(), 0)

    def test_admin_can_publish_country_targeted_task(self):
        db.session.add(UserRole(user_id=self.user_id, role_name="admin"))
        db.session.commit()
        with self.client.session_transaction() as session:
            session["control_center_user_id"] = str(self.user_id)
            session["control_center_authenticated_at"] = time.time()
        response = self.client.post("/control-center/tasks", data={
            "csrf_token": "test-csrf-token",
            "title": "US product feedback",
            "task_type": "survey",
            "package_key": "whatsapp-earn",
            "target_country": "US",
            "description": "Share feedback about our product page.",
            "instructions": "Complete the survey and share the reference number.",
            "budget_amount": "900",
        })
        self.assertEqual(response.status_code, 302)
        page = self.client.get("/control-center/tasks")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Available in", page.data)
        task = TaskOffer.query.one()
        self.assertEqual(task.target_country, "US")

    def test_order_creation_resumes_existing_pending_checkout(self):
        payment = self.create_pending_payment()
        payment.raw_request = {"links": [{
            "rel": "approve",
            "href": "https://www.sandbox.paypal.com/checkout/now?token=ORDER-TEST-1",
        }]}
        db.session.commit()
        with patch("app.paypal_json_request", return_value={
            "id": "ORDER-TEST-1",
            "status": "CREATED",
            "links": [{
                "rel": "approve",
                "href": "https://www.sandbox.paypal.com/checkout/now?token=ORDER-TEST-1",
            }],
        }) as paypal_request:
            response = self.client.post(
                "/payments/paypal/order",
                json={"amount": 10.00},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["payment_id"], payment.id)
        paypal_request.assert_called_once_with(
            "GET", "/v2/checkout/orders/ORDER-TEST-1"
        )

    def test_usd_deposit_input_is_saved_as_kes_and_charged_in_usd(self):
        self.user.country_code = "US"
        db.session.commit()
        with patch("app.paypal_json_request", return_value={
            "id": "ORDER-USD-TEST",
            "links": [{"rel": "approve", "href": "https://www.sandbox.paypal.com/checkout/now?token=ORDER-USD-TEST"}],
        }):
            response = self.client.post(
                "/payments/paypal/order",
                json={"amount": 10.00},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["amount_kes"], 1500)
        self.assertEqual(response.json["amount_usd"], "10.00")
        payment = Payment.query.one()
        self.assertEqual(payment.amount, 1500)
        self.assertEqual(payment.provider_amount, Decimal("10.00"))

    def test_wallet_only_credits_after_matching_completed_capture(self):
        payment = self.create_pending_payment()
        agent = User("Referring Agent", "agent@example.test", "test-hash")
        db.session.add(agent)
        db.session.flush()
        referral_code = APIKey(user_id=agent.id)
        db.session.add(referral_code)
        db.session.flush()
        db.session.add_all([
            UserRole(user_id=agent.id, role_name="agent"),
            Referral(
                referrer_user_id=agent.id,
                referred_user_id=self.user_id,
                referral_code_id=referral_code.id,
            ),
        ])
        db.session.commit()
        agent_id = agent.id
        with patch("app.paypal_json_request", return_value=self.completed_order(
            payment.checkout_request_id, payment.id
        )), patch("app.send_deposit_notification"):
            response = self.client.post(
                "/payments/paypal/capture",
                json={"payment_id": payment.id, "order_id": payment.checkout_request_id},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 200)
        db.session.expire_all()
        payment = db.session.get(Payment, payment.id)
        self.assertEqual(payment.status, "paid")
        self.assertEqual(payment.provider_reference, "CAPTURE-TEST-1")
        self.assertEqual(wallet_summary_for_user(self.user_id)["account_balance"], 2500)
        commission = AgentDepositCommission.query.one()
        self.assertEqual(commission.commission_target_amount, 1275)
        self.assertEqual(commission.commission_amount, 275)
        self.assertEqual(ReferralReward.query.count(), 2)
        self.assertEqual(wallet_summary_for_user(agent_id)["account_balance"], 1275)

    def test_mismatched_paypal_amount_does_not_credit_wallet(self):
        payment = self.create_pending_payment()
        with patch("app.paypal_json_request", return_value=self.completed_order(
            payment.checkout_request_id, payment.id, provider_amount="9.00"
        )):
            response = self.client.post(
                "/payments/paypal/capture",
                json={"payment_id": payment.id, "order_id": payment.checkout_request_id},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 409)
        db.session.expire_all()
        self.assertEqual(db.session.get(Payment, payment.id).status, "pending")
        self.assertEqual(wallet_summary_for_user(self.user_id)["account_balance"], 0)

    def test_invalid_webhook_signature_is_rejected(self):
        with patch("app.paypal_json_request", return_value={"verification_status": "FAILURE"}):
            response = self.client.post(
                "/payments/paypal/webhook",
                json={"event_type": "CHECKOUT.ORDER.APPROVED", "resource": {"id": "ORDER-TEST-1"}},
                headers={
                    "PAYPAL-AUTH-ALGO": "SHA256withRSA",
                    "PAYPAL-CERT-URL": "https://api.paypal.com/cert",
                    "PAYPAL-TRANSMISSION-ID": "transmission-test",
                    "PAYPAL-TRANSMISSION-SIG": "signature-test",
                    "PAYPAL-TRANSMISSION-TIME": "2026-10-13T00:00:00Z",
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Payment.query.count(), 0)

    def test_verified_approval_webhook_captures_and_credits(self):
        payment = self.create_pending_payment()
        with patch("app.paypal_json_request", side_effect=[
            {"verification_status": "SUCCESS"},
            self.completed_order(payment.checkout_request_id, payment.id),
        ]), patch("app.send_deposit_notification"):
            response = self.client.post(
                "/payments/paypal/webhook",
                json={"event_type": "CHECKOUT.ORDER.APPROVED", "resource": {"id": payment.checkout_request_id}},
                headers={
                    "PAYPAL-AUTH-ALGO": "SHA256withRSA",
                    "PAYPAL-CERT-URL": "https://api.paypal.com/cert",
                    "PAYPAL-TRANSMISSION-ID": "transmission-test",
                    "PAYPAL-TRANSMISSION-SIG": "signature-test",
                    "PAYPAL-TRANSMISSION-TIME": "2026-10-13T00:00:00Z",
                },
            )
        self.assertEqual(response.status_code, 200)
        db.session.expire_all()
        self.assertEqual(db.session.get(Payment, payment.id).status, "paid")
        self.assertEqual(wallet_summary_for_user(self.user_id)["account_balance"], 1500)

    def test_recharge_page_renders_paypal_method_and_conversion_preview(self):
        response = self.client.get("/recharge")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"PayPal", response.data)
        self.assertIn(b"USD", response.data)

    def test_legacy_deposit_url_redirects_to_recharge(self):
        response = self.client.get("/deposit", follow_redirects=False)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers.get("Location"), "/recharge")

    def test_paypal_return_page_contains_confirmation_action(self):
        payment = self.create_pending_payment()
        response = self.client.get(
            "/payments/paypal/return",
            query_string={"payment_id": payment.id, "token": payment.checkout_request_id},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Confirming your payment", response.data)
        self.assertIn(b"Check payment again", response.data)


if __name__ == "__main__":
    unittest.main()
