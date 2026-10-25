import atexit
import os
import tempfile
import unittest


test_db_fd, test_db_path = tempfile.mkstemp(prefix="skyview-account-closure-", suffix=".db")
os.close(test_db_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{test_db_path}"
os.environ["APP_ENV"] = "development"
os.environ["AUTO_CREATE_TABLES"] = "true"
os.environ["SECRET_KEY"] = "account-closure-test-secret"

from app import Payment, User, app, bcrypt, db, wallet_summary_for_user  # noqa: E402


def cleanup_test_database():
    with app.app_context():
        db.engine.dispose()
    if os.path.exists(test_db_path):
        os.unlink(test_db_path)


atexit.register(cleanup_test_database)


class AccountClosureTests(unittest.TestCase):
    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()

        self.user = User("Closure Member", "closure-member@example.test", "unused-hash")
        self.user.country_code = "KE"
        self.user.password_hash = bcrypt.generate_password_hash("StrongPass!123").decode("utf-8")
        db.session.add(self.user)
        db.session.flush()
        self.user_id = self.user.id
        self.payment = Payment(
            user_id=self.user_id,
            phone="254700000001",
            amount=7000,
            payment_type="wallet_deposit",
            status="paid",
            provider_reference="TEST-CLOSURE-REMAINING-FUNDS",
        )
        db.session.add(self.payment)
        db.session.commit()

        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = str(self.user_id)
            session["_fresh"] = True
            session["csrf_token"] = f"csrf-{self.user_id}"

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def test_delete_confirmation_modal_discloses_remaining_funds_and_requires_delete(self):
        self.assertEqual(wallet_summary_for_user(self.user_id)["account_balance"], 7000)

        page = self.client.get("/account-settings")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'id="account-delete-dialog"', page.data)
        self.assertIn(b"Type DELETE to confirm", page.data)
        self.assertIn(b"will not be paid out and will no longer be accessible", page.data)
        self.assertIn(b"confirm-dialog.js", page.data)

        rejected = self.client.post("/account-settings/close", data={
            "csrf_token": f"csrf-{self.user_id}",
            "current_password": "StrongPass!123",
            "confirmation": "delete",
        })
        self.assertEqual(rejected.status_code, 302)
        db.session.refresh(self.user)
        self.assertIsNone(self.user.deleted_at)

        closed = self.client.post("/account-settings/close", data={
            "csrf_token": f"csrf-{self.user_id}",
            "current_password": "StrongPass!123",
            "confirmation": "DELETE",
        })
        self.assertEqual(closed.status_code, 302)
        db.session.refresh(self.user)
        db.session.refresh(self.payment)
        self.assertIsNotNone(self.user.deleted_at)
        self.assertEqual(self.user.email, f"closed-{self.user_id}@deleted.invalid")
        self.assertEqual(self.payment.phone, "")
        self.assertEqual(self.payment.amount, 7000)


if __name__ == "__main__":
    unittest.main()
