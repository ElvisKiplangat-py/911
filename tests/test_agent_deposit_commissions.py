import atexit
import os
import tempfile
import unittest
from unittest.mock import patch


# Keep imports and database setup isolated from the developer's configured database.
test_db_fd, test_db_path = tempfile.mkstemp(prefix="skyview-agent-commission-", suffix=".db")
os.close(test_db_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{test_db_path}"
os.environ["APP_ENV"] = "development"
os.environ["AUTO_CREATE_TABLES"] = "true"
os.environ["SECRET_KEY"] = "agent-commission-test-secret"

from app import (  # noqa: E402
    APIKey,
    AgentDepositCommission,
    Payment,
    Referral,
    ReferralReward,
    User,
    UserRole,
    app,
    award_agent_deposit_commission,
    db,
    wallet_summary_for_user,
)


def cleanup_test_database():
    with app.app_context():
        db.engine.dispose()
    if os.path.exists(test_db_path):
        os.unlink(test_db_path)


atexit.register(cleanup_test_database)


class AgentDepositCommissionTests(unittest.TestCase):
    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()

        referrer = User("Agent Example", "agent@example.test", "test-hash")
        referred = User("Member Example", "member@example.test", "test-hash")
        db.session.add_all([referrer, referred])
        db.session.flush()
        self.referrer_id = referrer.id
        self.referred_id = referred.id
        referral_code = APIKey(user_id=referrer.id)
        db.session.add_all([
            UserRole(user_id=referrer.id, role_name="agent"),
            referral_code,
        ])
        db.session.flush()
        db.session.add(Referral(
            referrer_user_id=referrer.id,
            referred_user_id=referred.id,
            referral_code_id=referral_code.id,
        ))
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def record_paid_deposit(self, amount):
        checkout_request_id = f"test-checkout-{Payment.query.count() + 1}"
        payment = Payment(
            user_id=self.referred_id,
            phone="254700000001",
            amount=amount,
            payment_type="wallet_deposit",
            status="pending",
            checkout_request_id=checkout_request_id,
        )
        db.session.add(payment)
        db.session.commit()

        callback_url = "/payments/mpesa/callback"
        with patch("app.send_deposit_notification"):
            response = app.test_client().post(
                callback_url,
                query_string={"callback_token": app.config["MPESA_CALLBACK_TOKEN"]},
                json={
                    "Body": {
                        "stkCallback": {
                            "CheckoutRequestID": checkout_request_id,
                            "ResultCode": 0,
                            "ResultDesc": "Success",
                            "CallbackMetadata": {
                                "Item": [
                                    {"Name": "Amount", "Value": amount},
                                    {"Name": "PhoneNumber", "Value": 254700000001},
                                    {"Name": "MpesaReceiptNumber", "Value": f"TEST{payment.id}"},
                                ],
                            },
                        },
                    },
                },
            )
        self.assertEqual(response.status_code, 200)
        db.session.expire_all()
        paid_payment = db.session.get(Payment, payment.id)
        self.assertEqual(paid_payment.status, "paid")
        return paid_payment

    def test_installments_recalculate_lifetime_85_percent_share(self):
        # The KES 1,000 first-deposit bonus counts toward the cumulative 85% target.
        installments = [1000, 1000, 1000, 2000]
        expected_cumulative_targets = [850, 1700, 2550, 4250]
        expected_extra_credits = [0, 700, 1550, 3250]

        for amount, expected_target, expected_extra in zip(
            installments,
            expected_cumulative_targets,
            expected_extra_credits,
        ):
            self.record_paid_deposit(amount)
            entries = AgentDepositCommission.query.order_by(
                AgentDepositCommission.id.asc()
            ).all()
            self.assertEqual(entries[-1].commission_target_amount, expected_target)
            self.assertEqual(
                sum(entry.commission_amount for entry in entries),
                expected_extra,
            )

        agent_bonus = db.session.query(db.func.sum(ReferralReward.amount)).filter_by(
            recipient_user_id=self.referrer_id,
            recipient_role="referrer",
        ).scalar()
        paid_deposits = db.session.query(db.func.sum(Payment.amount)).filter_by(
            user_id=self.referred_id,
            payment_type="wallet_deposit",
            status="paid",
        ).scalar()
        agent_share = (paid_deposits * 8500) // 10_000

        self.assertEqual(agent_bonus, 1000)
        self.assertEqual(paid_deposits, 5000)
        self.assertEqual(agent_bonus + expected_extra_credits[-1], agent_share)
        self.assertEqual(
            wallet_summary_for_user(self.referrer_id)["account_balance"],
            agent_share,
        )
        # The referred member still receives the full deposits and their own KES 1,000 reward.
        self.assertEqual(
            wallet_summary_for_user(self.referred_id)["account_balance"],
            6000,
        )

    def test_duplicate_callback_does_not_credit_same_deposit_twice(self):
        payment = self.record_paid_deposit(2000)
        before = AgentDepositCommission.query.count()
        with patch("app.send_deposit_notification"):
            response = app.test_client().post(
                "/payments/mpesa/callback",
                query_string={"callback_token": app.config["MPESA_CALLBACK_TOKEN"]},
                json={
                    "Body": {
                        "stkCallback": {
                            "CheckoutRequestID": payment.checkout_request_id,
                            "ResultCode": 0,
                            "ResultDesc": "Success",
                            "CallbackMetadata": {
                                "Item": [
                                    {"Name": "Amount", "Value": payment.amount},
                                    {"Name": "PhoneNumber", "Value": 254700000001},
                                ],
                            },
                        },
                    },
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AgentDepositCommission.query.count(), before)

    def test_unpaid_deposit_is_not_counted(self):
        payment = Payment(
            user_id=self.referred_id,
            phone="+254700000001",
            amount=5000,
            payment_type="wallet_deposit",
            status="pending",
        )
        db.session.add(payment)
        db.session.commit()

        self.assertEqual(award_agent_deposit_commission(payment), 0)
        self.assertEqual(AgentDepositCommission.query.count(), 0)
        self.assertEqual(ReferralReward.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
